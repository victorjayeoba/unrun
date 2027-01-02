"""%%try loss > 10 on virtax, where each fix goes on from the memory of the program."""

import json
import time

from helpers import reply_for, run, start
from test_search import LEARN, REACHES, TRUTH, no_copy_stays, search  # noqa: F401

TRAINING = LEARN.replace("STEPS", "1200")
LOSS = "    loss = float(np.mean(wrong**2))\n"
TORCH = "%pip install -q torch --index-url https://download.pytorch.org/whl/cpu"
MODEL = """
import time, torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset

class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.Sequential(nn.Linear(20, 64), nn.Tanh(), nn.Linear(64, 1))

    def forward(self, x):
        return self.layers(x)
"""
# The rate grows by 2% in each step, and at some of them that is too much.
TRAIN = """
def train(model, batches, optimizer, schedule, epochs):
    for epoch in range(epochs):
        for x, y in batches:
            optimizer.zero_grad()
            loss = nn.functional.mse_loss(model(x), y)
            loss.backward()
            optimizer.step()
            schedule.step()
            seen.append(loss.item())
            time.sleep(0.1)

torch.manual_seed(0)
inputs, seen = torch.randn(2000, 20), []
wanted = inputs @ torch.randn(20, 1)
model = Net()
batches = DataLoader(TensorDataset(inputs, wanted), batch_size=100, shuffle=True)
optimizer = torch.optim.SGD(model.parameters(), lr=0.01, momentum=0.9)
schedule = torch.optim.lr_scheduler.ExponentialLR(optimizer, gamma=1.02)
train(model, batches, optimizer, schedule, 15)
"""
TORCH_LOSS = "            loss = nn.functional.mse_loss(model(x), y)\n"


def try_fixes(client, condition, *fixes):
    began = time.perf_counter()
    said = run(client, "\n".join([f"%%try {condition}", *fixes]), 180)
    print(f"{said}\n{time.perf_counter() - began:.1f} s")
    return said


def seen(client):
    return json.loads(run(client, "import json; print(json.dumps(seen))", 60))


def test_each_fix_ends_as_the_training_with_that_fix_in_it(client):
    training = start(client, TRAINING)
    assert reply_for(client, training, 90)["status"] == "ok"
    now = seen(client)
    step, before, after = eval(run(client, TRUTH), {"nan": float("nan")})
    fixes = "rate = rate / 100", "pass", "rate = rate / 2"
    said = try_fixes(client, "loss > 10", *fixes)
    assert "line 9: loss = float(np.mean(wrong**2))" in said
    assert f"loss: {before:.4g}, then {after:.4g}" in said
    helped, useless, for_a_while = [
        line for line in said.splitlines() if line.startswith("try-")
    ]
    assert "ended, " in helped
    # It went on until the loss was no number any more.
    assert "still loss > 10 at the end, " in useless and "loss: nan" in useless
    assert "loss > 10 again, line 9, " in for_a_while
    assert seen(client) == now
    assert "try-1 (rate = rate / 100): cell 1" in run(client, "%tree")
    run(client, "%switch try-1", 60)
    tried = seen(client)
    assert len(tried) == 1200 and tried[:step] == now[:step]
    # The same in one go, as if the fix had been in the program.
    fixed = TRAINING.replace("    time.sleep(0.02)\n", "").replace(
        LOSS, f"    if step == {step}: {fixes[0]}\n{LOSS}"
    )
    run(client, fixed, 60)
    assert seen(client) == tried


def test_the_cell_goes_on_while_its_fixes_are_tried(client):
    training = start(client, LEARN.replace("STEPS", "10**9"))
    time.sleep(28)
    asked = start(client, "%%try loss > 10\nrate = 0.02\npass")
    table = ""
    while not ("runs, 3 s" in table and "still loss > 10, 3 s" in table):
        msg = client.get_iopub_msg(timeout=90)
        table = msg["content"].get("data", {}).get("text/plain", table)
    print(table)
    # The stop button ends the fixes, and the next one the cell.
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, asked, 60)["status"] == "ok"
    client.control_channel.send(client.session.msg("interrupt_request", {}))
    assert reply_for(client, training, 60)["ename"] == "KeyboardInterrupt"
    assert run(client, "loss < 10") == "False"
    assert "on branch try-1" in run(client, "%switch try-1", 60)
    assert run(client, "loss < 10, rate < 1, len(seen) - step in (0, 1)") == str(
        (True, True, True)
    )


def test_fixes_reach_nothing_outside_until_one_is_the_notebook(client):
    run(client, REACHES)
    run(client, "sent, reached = 0, []\nsent = 20\nreached.append(reaches())")
    assert run(client, "reached") == "[True]"
    said = try_fixes(client, "sent > 10", "reached.append('fix')")
    assert "still sent > 10 at the end" in said
    run(client, "def send(much):\n    got = much * 2\n    return reaches(), got")
    run(client, "much = 9\nreached = send(much)")
    said = try_fixes(client, "got > 10", "much = 1")
    assert "%switch try-1" in said
    run(client, "%switch try-1", 60)
    assert run(client, "reached") == "(False, 2)"
    assert run(client, "reaches()") == "True"


def test_a_training_in_pytorch(client):
    """Nothing in it knows of unrun, and it has far more libraries than the others."""
    run(client, TORCH, 300)
    run(client, MODEL, 60)
    assert reply_for(client, start(client, TRAIN), 120)["status"] == "ok"
    now = seen(client)
    step, before, after = eval(run(client, TRUTH), {"nan": float("nan")})
    rate = "optimizer.param_groups[0]['lr']"
    fixes = f"{rate} = 0.01; schedule.gamma = 1", "schedule.gamma = 1", f"{rate} /= 10"
    said = try_fixes(client, "loss > 10", *fixes)
    assert TORCH_LOSS.strip() in said
    assert f"loss: {before:.4g}, then {after:.4g}" in said
    helped, useless, for_a_while = [
        line for line in said.splitlines() if line.startswith("try-")
    ]
    assert "ended, " in helped and "still loss > 10 at the end, " in useless
    assert "loss > 10 again, line 5, " in for_a_while
    assert str(seen(client)) == str(now)

    assert TORCH_LOSS.strip() in search(client, "loss > 10")
    assert run(client, "len(seen), seen[-1]") == str((step, before))

    # To the last bit as if the fix had been in the program.
    run(client, "%switch try-1", 60)
    tried = seen(client)
    fixed = TRAIN.replace("            time.sleep(0.1)\n", "").replace(
        TORCH_LOSS, f"            if len(seen) == {step}: {fixes[0]}\n{TORCH_LOSS}"
    )
    run(client, fixed, 120)
    assert seen(client) == tried and len(tried) == len(now)
