"""Per-preview port policy and wall-clock limit for blocking HTTP transports."""
import ipaddress
import math
import multiprocessing
import re
import signal
import time

import idna


class PreviewError(Exception):
    def __init__(self, status, detail, *, plain=False, reason=None):
        super().__init__(detail)
        self.status = status
        self.plain = plain
        self.reason = reason or detail
        self.host = None
        self.port = None
        self.elapsed = 0.0


def canonical_host(host):
    host = host.rstrip(".").lower()
    if "%" in host:
        raise ValueError("Invalid host")
    try:
        address = ipaddress.ip_address(host)
        return str(getattr(address, "ipv4_mapped", None) or address)
    except ValueError:
        return idna.encode(host, uts46=True, std3_rules=True).decode("ascii")


def allowed_ports(entries):
    if isinstance(entries, str):
        entries = entries.split()
    pairs = set()
    for entry in entries or ():
        match = re.fullmatch(r"(?:\[([0-9a-fA-F:.]+)\]|([^:\[\]\s]+)):([0-9]{1,5})", entry)
        if not match:
            raise ValueError("Expected an exact host:port")
        literal, name, port_text = match.groups()
        host = canonical_host(str(ipaddress.IPv6Address(literal)) if literal else name)
        port = int(port_text)
        if not 1 <= port <= 65535:
            raise ValueError("Port outside 1-65535")
        pairs.add((host, port))
    return pairs


def check_port(host, port, exceptions):
    if port in (80, 443):
        return
    try:
        permitted = (canonical_host(host), port) in exceptions
    except ValueError:
        permitted = False
    if not permitted:
        raise PreviewError(409, "Upstream destination port is not allowed.")


class Deadline:
    def __init__(self, end):
        self.end = end

    def remaining(self):
        remaining = self.end - time.monotonic()
        if remaining <= 0:
            raise PreviewError(504, "Upstream request timed out.")
        return remaining

    def cap(self, timeout):
        remaining = self.remaining()
        if isinstance(timeout, tuple):
            return tuple(min(value, remaining) for value in timeout)
        return min(timeout, remaining)


def _produce(fetch, options, deadline, writer):
    # Also release the socket/resolver if the web worker itself disappears.
    with writer:
        try:
            if hasattr(signal, "setitimer"):
                signal.signal(signal.SIGALRM, signal.SIG_DFL)
                signal.setitimer(signal.ITIMER_REAL, deadline.remaining())

            def target(host, port):
                writer.send(("target", host, port))

            inspection = options.get("inspection")
            if inspection:
                inspection.report = writer.send
            content_type, encoding, body = fetch(deadline, target, **options)
            deadline.remaining()
            writer.send(("ready", content_type, encoding))
            writer.send_bytes(body)
            if inspection:
                inspection.send_result(writer, body)
        except PreviewError as exc:
            writer.send(("error", exc.status, str(exc), exc.plain, exc.reason))
        except Exception as exc:
            # Transport exceptions can contain a signed URL or proxy credentials.
            writer.send(("error", 502, "Upstream connection failed.", False, type(exc).__name__))


def run_preview(fetch, options, seconds):
    """Run one fetch in a disposable process forked from a clean interpreter."""
    seconds = float(seconds)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Expected a positive total timeout")
    start = time.monotonic()
    deadline = Deadline(start + seconds)
    # A forkserver avoids forking a threaded WSGI process and amortizes startup.
    methods = multiprocessing.get_all_start_methods()
    method = "forkserver" if "forkserver" in methods else "spawn"
    context = multiprocessing.get_context(method)
    reader, writer = context.Pipe(duplex=False)
    worker = context.Process(
        target=_produce, args=(fetch, options, deadline, writer), daemon=True,
    )
    host = port = None
    inspection = options.get("inspection")
    with reader, writer:
        try:
            worker.start()
            writer.close()
            while reader.poll(deadline.remaining()):
                message = reader.recv()
                if message[0] == "target":
                    _, host, port = message
                elif message[0] == "upstream":
                    _, inspection.stage, inspection.status = message
                elif message[0] == "error":
                    _, status, detail, plain, reason = message
                    raise PreviewError(status, detail, plain=plain, reason=reason)
                elif message[0] == "ready":
                    body = reader.recv_bytes()
                    remaining = deadline.remaining()
                    if inspection:
                        inspection.host = host
                        inspection.receive_result(reader, remaining)
                    return message[1], message[2], body
            raise PreviewError(504, "Upstream request timed out.")
        except (EOFError, OSError):
            if time.monotonic() >= deadline.end:
                error = PreviewError(504, "Upstream request timed out.")
            else:
                error = PreviewError(502, "Upstream connection failed.")
        except PreviewError as exc:
            error = exc
        finally:
            if worker.pid is not None:
                if worker.is_alive():
                    worker.kill()
                worker.join()
            worker.close()
    error.host, error.port = host, port
    error.elapsed = time.monotonic() - start
    raise error
