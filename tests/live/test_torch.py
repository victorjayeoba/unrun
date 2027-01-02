"""An ordinary training in PyTorch on virtax, which unrun knows nothing about."""

import json

from helpers import reply_for, run, start
from test_search import TRUTH, no_copy_stays, search  # noqa: F401
from test_tries import try_fixes

INSTALL = "%pip install -q torch --index-url https://download.pytorch.org/whl/cpu"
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
wanted = inputs @ torch.randn(20, 1) * 3
model = Net()
batches = DataLoader(TensorDataset(inputs, wanted), batch_size=100, shuffle=True)
optimizer = torch.optim.SGD(model.parameters(), lr=0.02, momentum=0.9)
schedule = torch.optim.lr_scheduler.ExponentialLR(optimizer, gamma=1.02)
train(model, batches, optimizer, schedule, 15)
"""
LOSS = "            loss = nn.functional.mse_loss(model(x), y)\n"


def seen(client):
    return json.loads(run(client, "import json; print(json.dumps(seen))", 60))


def test_a_training_in_pytorch_is_found_and_mended(client):
    print(run(client, INSTALL, 300))
    print(run(client, f"{MODEL}print(torch.__version__)", 60))
    assert reply_for(client, start(client, TRAIN), 120)["status"] == "ok"
    now = seen(client)
    step, before, after = eval(run(client, TRUTH), {"nan": float("nan")})
    print(f"broke at step {step} of {len(now)}: {before} then {after}")

    fixes = "schedule.gamma = 0.9", "pass"
    said = try_fixes(client, "loss > 10", *fixes)
    assert LOSS.strip() in said
    assert f"loss: {before:.4g}, then {after:.4g}" in said
    helped, useless = [x for x in said.splitlines() if x.startswith("try-")]
    assert "ended, " in helped and "still loss > 10 at the end, " in useless
    assert str(seen(client)) == str(now)

    assert LOSS.strip() in search(client, "loss > 10")
    assert run(client, "len(seen), seen[-1]") == str((step, before))
    # The model is as it was then, so it can be looked at and trained on.
    assert run(client, "all(p.isfinite().all() for p in model.parameters())") == "True"

    # As if the fix had been in the program, to the last bit.
    run(client, "%switch try-1", 60)
    tried = seen(client)
    fixed = TRAIN.replace("            time.sleep(0.1)\n", "").replace(
        LOSS, f"            if len(seen) == {step}: {fixes[0]}\n{LOSS}"
    )
    run(client, fixed, 120)
    assert seen(client) == tried and len(tried) == len(now)
