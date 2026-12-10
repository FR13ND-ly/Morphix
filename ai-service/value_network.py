import copy
import time

POSITIONS = [(0, 0), (-1, 0), (0, -1), (0, 1), (1, 0)]
VERIFIED_MAX = 20
WIDTH = 16


def sandpile_next(values, torch):
    topples = (values >= 4).to(values.dtype)
    return values[..., 0] - 4 * topples[..., 0] + topples[..., 1:].sum(dim=-1)


def neighbourhoods(grid, border, torch):
    height, width = grid.shape[-2:]
    out = []
    for dr, dc in POSITIONS:
        rows, cols = torch.arange(height) + dr, torch.arange(width) + dc
        if border is None:
            out.append(grid[..., rows % height, :][..., cols % width])
            continue
        shifted = grid[..., rows.clamp(0, height - 1), :][..., cols.clamp(0, width - 1)].clone()
        outside = ((rows < 0) | (rows >= height))[:, None] | ((cols < 0) | (cols >= width))[None, :]
        shifted[..., outside] = 0
        out.append(shifted)
    return torch.stack(out, dim=-1)


def build(torch, width=WIDTH):
    nn = torch.nn

    def reader():
        return nn.Sequential(nn.Linear(1, width), nn.ReLU(), nn.Linear(width, width), nn.ReLU(),
                             nn.Linear(width, 1))

    class SandpileNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.cell = reader()
            self.neighbour = reader()

        def forward(self, values):
            own = self.cell(values[..., :1])[..., 0]
            received = self.neighbour(values[..., 1:, None])[..., 0].sum(dim=-1)
            return values[..., 0] + own + received

        def step(self, grid, border):
            return torch.round(self(neighbourhoods(grid, border, torch))).clamp_min(0) + 0.0

    return SandpileNet()


def every_neighbourhood(torch):
    values = torch.arange(VERIFIED_MAX + 1, dtype=torch.float32)
    return torch.cartesian_prod(*[values] * len(POSITIONS))


def verify(model, torch):
    grains = every_neighbourhood(torch)
    with torch.inference_mode():
        predicted = torch.cat([torch.round(model(chunk)) for chunk in grains.split(1 << 18)])
    return int((predicted == sandpile_next(grains, torch)).sum()), len(grains)


def transitions(frames, border, torch):
    inputs, targets = [], []
    for simulation in frames:
        grids = torch.tensor(simulation, dtype=torch.float32)
        inputs.append(neighbourhoods(grids[:-1], border, torch).reshape(-1, len(POSITIONS)))
        targets.append(grids[1:].reshape(-1))
    return torch.cat(inputs), torch.cat(targets)


def train(frames, border, epochs=60, seconds=600, seed=0, progress=None):
    import torch
    torch.manual_seed(seed)
    started = time.monotonic()
    inputs, targets = transitions(frames, border, torch)
    disagree = int((sandpile_next(inputs, torch) != targets).sum())
    if disagree:
        raise ValueError(f"{disagree} transitions do not follow the sandpile rule")
    unique, index = torch.unique(inputs, dim=0, return_inverse=True)
    wanted = torch.zeros(len(unique))
    wanted[index] = targets
    model = build(torch)
    optimizer = torch.optim.Adam(model.parameters(), lr=3e-3)
    steps_per_epoch = 50
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, epochs * steps_per_epoch, eta_min=1e-5)
    history, best = [], None
    for epoch in range(1, epochs + 1):
        model.train()
        for _ in range(steps_per_epoch):
            loss = torch.nn.functional.mse_loss(model(unique), wanted)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            scheduler.step()
        model.eval()
        correct, total = verify(model, torch)
        history.append({"epoch": epoch, "loss": round(float(loss.detach()), 8), "correct": correct})
        if best is None or correct > best[0]:
            best = (correct, epoch, copy.deepcopy(model.state_dict()))
        if progress:
            progress({"phase": "training", "epoch": epoch, "epochs": epochs, "correct": correct,
                      "neighborhoods": total})
        if correct == total or time.monotonic() - started > seconds:
            break
    model.load_state_dict(best[2])
    correct, total = verify(model, torch)
    report = {
        "neighborhoods": total, "correct": correct, "exact": correct == total,
        "deterministic": True, "tolerance": None, "max_error": None, "mean_error": None,
        "seen_in_training": len(unique), "pairs": sum(len(s) - 1 for s in frames),
        "simulations": len(frames), "transitions": len(targets), "epochs": len(history),
        "best_epoch": best[1], "stopped": "exact" if correct == total else "epochs",
        "seconds": round(time.monotonic() - started, 1),
        "parameters": sum(p.numel() for p in model.parameters()), "history": history,
    }
    return model, report


def save(model, path, torch):
    torch.save({"state_dict": model.state_dict(), "width": WIDTH}, path)


def load(path, torch):
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    model = build(torch, checkpoint["width"])
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return model


def rollout(model, grid, border, steps, torch):
    value = torch.tensor(grid, dtype=torch.float32)
    generations = [grid]
    with torch.inference_mode():
        for _ in range(steps):
            value = model.step(value, border)
            generations.append(value.tolist())
    return generations
