import socket

HOST = "127.0.0.1"


def _try_bind(port: int) -> int | None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((HOST, port))
        except OSError:
            return None
        return probe.getsockname()[1]


def pick_port(preferred: int) -> int:
    chosen = _try_bind(preferred)
    if chosen is not None:
        return chosen
    fallback = _try_bind(0)
    if fallback is None:
        raise OSError("no free port on 127.0.0.1")
    return fallback
