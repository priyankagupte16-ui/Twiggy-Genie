import cloud_runtime


def test_cloud_ports_are_distinct():
    first, second = cloud_runtime._available_ports()
    assert first != second


def test_cloud_chat_limit(monkeypatch):
    monkeypatch.setattr(cloud_runtime, "_chat_turns", cloud_runtime.deque())
    monkeypatch.setattr(cloud_runtime.time, "monotonic", lambda: 100.0)
    assert all(cloud_runtime.allow_cloud_chat() for _ in range(6))
    assert not cloud_runtime.allow_cloud_chat()
    monkeypatch.setattr(cloud_runtime.time, "monotonic", lambda: 161.0)
    assert cloud_runtime.allow_cloud_chat()
