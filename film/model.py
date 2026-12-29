import numpy as np

np.seterr(all="ignore")
x = np.linspace(-3, 3, 50_000)[:, None]
y = np.sin(3 * x)
rng = np.random.default_rng(0)
a, b, c = 2 * rng.normal(size=(1, 32)), rng.normal(size=32), np.zeros((32, 1))
step, loss = 0, 1.0


def train(rate, grow=1, steps=None):
    global a, b, c, step, loss
    until = steps and step + steps
    while step != until:
        h = np.tanh(x @ a + b)
        wrong = h @ c - y
        back = wrong @ c.T * (1 - h**2)
        a -= rate * x.T @ back / len(x)
        b -= rate * back.mean(0)
        c -= rate * h.T @ wrong / len(x)
        loss, step, rate = np.mean(wrong**2), step + 1, rate * grow
        if step % 100 == 0:
            print(f"step {step:4}   loss {loss:.3g}")
