"""Tiny Gemini client for testing: gemget.py URL [--cert] -> prints header + body."""
import socket, ssl, sys, os
url = sys.argv[1]
host, port = "localhost", 1968
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
if "--cert" in sys.argv:
    d = os.path.dirname(__file__)
    ctx.load_cert_chain(os.path.join(d, "client-cert.pem"), os.path.join(d, "client-key.pem"))
with socket.create_connection((host, port)) as s, ctx.wrap_socket(s, server_hostname=host) as t:
    t.sendall((url + "\r\n").encode())
    data = b""
    while (chunk := t.recv(65536)):
        data += chunk
sys.stdout.write(data.decode())
