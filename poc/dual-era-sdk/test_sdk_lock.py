"""独立验收门槛，避免把旧版本上的兼容性预检当作目标版本验收。"""

from importlib.metadata import version


def test_sdk_lock():
    assert (version("mcp"), version("mcp-types")) == ("2.4.1", "2.4.1")
