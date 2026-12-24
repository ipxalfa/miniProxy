
import socket
import socketserver
import select
import os
import threading
from datetime import datetime
from urllib.parse import urlsplit

# ============== CONFIGURATION ==============

HOST = "0.0.0.0"
PORT = 8080

BUFFER_SIZE = 65536
TIMEOUT = 120

LOG_DIR = "logs"
LOG_FILE = os.path.join(LOG_DIR, "proxy.log")

# ===========================================

log_lock = threading.Lock()


def write_log(client_ip, website, method, port, status):
    os.makedirs(LOG_DIR, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    log_entry = (
        f"[{timestamp}] "
        f"CLIENT={client_ip} | "
        f"WEBSITE={website} | "
        f"METHOD={method} | "
        f"PORT={port} | "
        f"STATUS={status}\n"
    )

    with log_lock:
        with open(LOG_FILE, "a", encoding="utf-8") as file:
            file.write(log_entry)
            file.flush()

    print(log_entry.strip())


def send_error(client, code, message):
    response = (
        f"HTTP/1.1 {code} {message}\r\n"
        "Connection: close\r\n"
        "Content-Length: 0\r\n\r\n"
    )
    client.sendall(response.encode())


def relay(client, remote):
    sockets = [client, remote]

    while True:
        readable, _, exceptional = select.select(
            sockets, [], sockets, TIMEOUT
        )

        if exceptional or not readable:
            return

        for current in readable:
            other = remote if current is client else client

            try:
                data = current.recv(BUFFER_SIZE)

                if not data:
                    return

                other.sendall(data)

            except OSError:
                return


class ProxyHandler(socketserver.BaseRequestHandler):

    def handle(self):
        client = self.request
        remote = None

        client_ip = self.client_address[0]

        client.settimeout(TIMEOUT)

        try:
            data = b""

            while b"\r\n\r\n" not in data:
                chunk = client.recv(4096)

                if not chunk:
                    return

                data += chunk

                if len(data) > 65536:
                    send_error(client, 431, "Headers Too Large")
                    write_log(
                        client_ip, "-", "-", "-", "REJECTED_431"
                    )
                    return

            header_data, body_data = data.split(b"\r\n\r\n", 1)

            lines = header_data.decode(
                "iso-8859-1"
            ).split("\r\n")

            parts = lines[0].split(" ", 2)

            if len(parts) != 3:
                send_error(client, 400, "Bad Request")
                write_log(
                    client_ip, "-", "-", "-", "REJECTED_400"
                )
                return

            method, target, version = parts

            # HTTPS CONNECT
            if method.upper() == "CONNECT":

                host, sep, port = target.rpartition(":")

                if not sep or not host:
                    send_error(client, 400, "Invalid CONNECT")
                    return

                port = int(port)

                if port != 443:
                    send_error(client, 403, "Port Not Allowed")
                    write_log(
                        client_ip, host, method, port, "REJECTED"
                    )
                    return

                write_log(
                    client_ip, host, method, port, "CONNECTING"
                )

                remote = socket.create_connection(
                    (host, port), timeout=TIMEOUT
                )

                client.sendall(
                    b"HTTP/1.1 200 Connection Established\r\n\r\n"
                )

                write_log(
                    client_ip, host, method, port, "CONNECTED"
                )

                relay(client, remote)
                return

            # HTTP requests
            parsed = urlsplit(target)

            if parsed.scheme != "http" or not parsed.hostname:
                send_error(client, 400, "Invalid HTTP URL")
                return

            host = parsed.hostname
            port = parsed.port or 80

            if port != 80:
                send_error(client, 403, "Port Not Allowed")
                write_log(
                    client_ip, host, method, port, "REJECTED"
                )
                return

            write_log(
                client_ip, host, method, port, "CONNECTING"
            )

            remote = socket.create_connection(
                (host, port), timeout=TIMEOUT
            )

            path = parsed.path or "/"

            if parsed.query:
                path += "?" + parsed.query

            outgoing = [f"{method} {path} {version}"]

            for line in lines[1:]:
                if ":" not in line:
                    continue

                key = line.split(":", 1)[0].strip().lower()

                if key in (
                    "proxy-authorization",
                    "proxy-connection",
                    "connection"
                ):
                    continue

                outgoing.append(line)

            outgoing.append("Connection: close")

            request = "\r\n".join(outgoing) + "\r\n\r\n"

            remote.sendall(request.encode("iso-8859-1"))

            if body_data:
                remote.sendall(body_data)

            write_log(
                client_ip, host, method, port, "CONNECTED"
            )

            relay(client, remote)

        except Exception as error:
            write_log(
                client_ip,
                "-",
                "-",
                "-",
                f"ERROR: {str(error)}"
            )

        finally:
            if remote:
                try:
                    remote.close()
                except OSError:
                    pass


class ThreadedProxy(socketserver.ThreadingTCPServer):

    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":

    os.makedirs(LOG_DIR, exist_ok=True)

    print("=" * 45)
    print("       WEB PROXY SERVER")
    print("=" * 45)

    print(f"Address: {HOST}")
    print(f"Port: {PORT}")
    print("Authentication: DISABLED")
    print(f"Log file: {LOG_FILE}")
    print("Server is running...")

    with ThreadedProxy((HOST, PORT), ProxyHandler) as server:

        try:
            server.serve_forever()

        except KeyboardInterrupt:
            print("Proxy server stopped.")
