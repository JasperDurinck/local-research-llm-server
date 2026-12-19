"""A small setup file from a few values: for setup.py, before the packages of the server are there."""
import json


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(map(_val, v)) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_val(x)}" for k, x in v.items()) + "}"
    return json.dumps(str(v), ensure_ascii=False)


def dumps(config, access):
    return "version = 1\n\n[config]\n" + "".join(f"{k} = {_val(v)}\n" for k, v in config.items()) + "\n[access]\n" + "".join(f"{k} = {_val(v)}\n" for k, v in access.items())
