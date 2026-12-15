"""How far a run has got, and roughly how long is left. Kept as JSON in runs.progress."""
import json
import time


class Progress:
    """One execution of a run. A part is one page of the run's list; a part with more to do than others
    carries a bigger `weight`, and may report its own steps (e.g. product 6 of 63)."""

    def __init__(self, parts, clock=time.time):
        self.weights = [getattr(part, "weight", 1) for part in parts]
        self.done = set()
        self.steps = {}        # part -> (done, total, text), for the parts being captured now
        self.began = clock()
        self.clock = clock
        self.paused_at = None  # while paused: since when
        self.paused_for = 0    # seconds spent paused before

    def step(self, part, done, total, text=""):
        self.steps[part] = (done, total, text)

    def pause(self):
        if self.paused_at is None:
            self.paused_at = self.clock()

    def resume(self):
        if self.paused_at is not None:
            self.paused_for += self.clock() - self.paused_at
            self.paused_at = None

    def finish(self, part):
        self.done.add(part)
        self.steps.pop(part, None)

    def to_json(self):
        amount = sum(self.weights[i] for i in self.done)
        amount += sum(self.weights[i] * d / t for i, (d, t, _) in self.steps.items() if t)
        return json.dumps({"began": self.began, "paused_at": self.paused_at, "paused_for": self.paused_for,
                           "parts": len(self.weights), "done": len(self.done),
                           "fraction": amount / (sum(self.weights) or 1),
                           "now": [text for _, (_, _, text) in sorted(self.steps.items()) if text]})


def _duration(seconds):
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def view(text, clock=time.time):
    """What the run page shows, or None for a run without progress information."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return None
    fraction = min(max(data["fraction"], 0), 1)
    paused = data.get("paused_at") is not None
    elapsed = max((data["paused_at"] if paused else clock()) - data["began"] - data.get("paused_for", 0), 0)
    if paused:
        left = "paused"
    elif fraction >= 0.03 and elapsed >= 60:
        left = "about " + _duration(elapsed * (1 - fraction) / fraction) + " left"
    else:
        left = "estimating time left\u2026"
    pages = f"{data['done']} of {data['parts']} page{'s' if data['parts'] != 1 else ''} done"
    return {"percent": int(fraction * 100),
            "text": " \u00b7 ".join([pages] + data["now"]),
            "paused": paused,
            "time": f"{'ran' if paused else 'running'} {_duration(elapsed)} \u00b7 {left}"}
