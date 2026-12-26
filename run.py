"""Starts everything: the page for the owner (http://localhost:8000), the two helpers that use the graphics card, and with
LAN_PORT set an HTTPS address for the team on other computers. Ctrl+C ends the calls politely and stops all of it.

    python run.py [--open]        --open: show the page in the browser
"""
import asyncio
import contextlib
import ctypes
import datetime as dt
import ipaddress
import signal
import socket
import sys
import threading
import webbrowser

import uvicorn

from app import config


def certificate(ips):
    """A self-signed certificate for this computer. Browsers show a warning once; it is needed for microphone access."""
    crt, key = config.DATA_DIR / "lan.crt", config.DATA_DIR / "lan.key"
    if crt.exists() and key.exists():
        return crt, key
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Call centre")])
    now = dt.datetime.now(dt.timezone.utc)
    alt = [x509.DNSName(socket.gethostname()), x509.DNSName("localhost"), *(x509.IPAddress(ipaddress.ip_address(i)) for i in ips)]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=800)).add_extension(x509.SubjectAlternativeName(alt), False).sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key


def listen(host, port, setting):
    """Take the port ourselves. If uvicorn fails to, it exits with a code of its own and says nothing the owner could use."""
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind((host, port))
    except OSError:
        sys.exit(f"Another program is using port {port}. Close it, or put {setting}={port + 10} into the .env file, then start again.")
    return s


async def main(host="0.0.0.0", browser=False):
    """Runs until Ctrl+C. If something essential fails instead, returns a sentence about it."""
    if config.VOICE_ENGINE == "voxcpm2":
        required = [config.RUNTIME / "vox-libs" / "voxcpm" / "__init__.py",
                    config.ASSETS_DIR / "voxcpm2.safetensors", config.VOX_DIR / "model.safetensors",
                    config.VOX_DIR / "audiovae.pth", config.VOX_DIR / "config.json", config.VOX_DIR / "tokenizer.json"]
        if any(not p.is_file() for p in required):
            return f'VoxCPM2 needs installation. Run & "{sys.executable}" install-voice.py from the Switchboard folder.'
    sys.setswitchinterval(0.001)                       # a busy thread may hold up the calls for 1 ms at a time, not for 5
    from app import server                             # a second copy on the same data ends here
    common = dict(log_level="warning", ws_max_size=2 ** 20, ws_ping_interval=10, ws_ping_timeout=10, ws_per_message_deflate=False,
                  timeout_graceful_shutdown=3)
    doors = [(listen("127.0.0.1", config.HTTP_PORT, "HTTP_PORT"), uvicorn.Config(server.app, **common))]
    if config.LAN_PORT:
        sock = listen(host, config.LAN_PORT, "LAN_PORT")
        crt, key = certificate(server.lan_ips())
        doors.append((sock, uvicorn.Config(server.app, lifespan="off", ssl_certfile=str(crt), ssl_keyfile=str(key), **common)))

    stop, loop = asyncio.Event(), asyncio.get_running_loop()
    if config.VOICE_TEST:
        server.app.state.stop_test = stop

    def ask_to_stop(sig, _):
        signal.signal(sig, signal.SIG_DFL)             # pressing it a second time ends the app on the spot
        loop.call_soon_threadsafe(stop.set)
    signal.signal(signal.SIGINT, ask_to_stop)
    signal.signal(signal.SIGBREAK, ask_to_stop)
    hurry, closed = threading.Event(), threading.Event()

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
    def window_closed(event):                          # Windows ends the app when this returns, and after 5 s in any case
        if event < 2:                                  # Ctrl+C or Ctrl+Break, see above
            return False
        hurry.set()
        loop.call_soon_threadsafe(stop.set)
        return closed.wait(5)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(window_closed, True)

    webs, running = [], []
    for sock, conf in doors:
        web = uvicorn.Server(conf)
        web.capture_signals = contextlib.nullcontext   # it would close every connection first, and with them the calls
        webs.append(web)
        running.append(asyncio.create_task(web.serve(sockets=[sock])))
        while not web.started and not running[-1].done():
            await asyncio.sleep(0.05)
    print(f"Open {server.URL}", flush=True)
    for url in server.lan_urls():
        print(f"The team on other computers: {url}", flush=True)
    if browser:
        webbrowser.open(server.URL)

    loading = server.app.state.loading
    waiting = {asyncio.create_task(stop.wait()), *running}
    await asyncio.wait({loading, *waiting}, return_when=asyncio.FIRST_COMPLETED)
    failed = loading.exception() if loading.done() else None
    if loading.done() and not failed:
        await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
    print("Closing the app.", flush=True)
    await server.close(hurry.is_set())
    closed.set()
    for web in webs:
        web.should_exit = True
    await asyncio.gather(*running)
    return failed and str(failed)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(browser="--open" in sys.argv)))
