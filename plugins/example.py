"""Example of a check of your own: copy this file, change it, and choose it under Settings, Filters. Called in a thread."""


def check(text, where, done):
    """text: the question, or the answer so far. where: "input" or "output". done: the answer is complete."""
    if "example forbidden phrase" in text.lower():
        return {"action": "stop", "reason": "example"}
    return {"action": "allow"}
