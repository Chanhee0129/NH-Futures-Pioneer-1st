"""For the dedicated test subprocess only; no network or broker calls can escape."""
import socket


def blocked(*args, **kwargs):
    raise AssertionError('NETWORK_DISABLED_DURING_HISTORICAL_RECOVERY_TESTS')


def pytest_sessionstart(session):
    socket.socket.connect = blocked
    socket.socket.connect_ex = blocked
    socket.create_connection = blocked
    socket.getaddrinfo = blocked
