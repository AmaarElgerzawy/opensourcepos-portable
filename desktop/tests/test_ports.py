import socket

from ospos_launcher.ports import pick_port


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_pick_port_returns_preferred_when_free() -> None:
    preferred = _free_port()
    assert pick_port(preferred) == preferred


def test_pick_port_falls_back_when_taken() -> None:
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        chosen = pick_port(taken)
        assert chosen != taken
        assert chosen > 0
