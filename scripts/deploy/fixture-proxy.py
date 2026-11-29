"""TLS proxy for the throwaway Docker QA only. Not a production proxy."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ssl
import sys


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return

    def route(self):
        length=self.headers.get("Content-Length","0")
        if not length.isdecimal() or int(length)>256*1024 or not self.path.startswith("/"):
            return self.send_error(400)
        upstream=HTTPConnection("127.0.0.1",8000,timeout=15)
        keep={"host","accept","content-type","authorization","origin","cookie","x-csrf-token"}
        headers={k:v for k,v in self.headers.items() if k.lower() in keep}
        headers.update({"X-Forwarded-For":"127.0.0.1","X-Forwarded-Proto":"https"})
        try:
            upstream.request(self.command,self.path,body=self.rfile.read(int(length)) if int(length) else None,headers=headers)
            response=upstream.getresponse()
            body=response.read()
            self.send_response(response.status)
            for key,value in response.getheaders():
                if key.lower() not in {"content-length","date","server","connection","transfer-encoding"}:
                    self.send_header(key,value)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            upstream.close()

    do_GET=do_POST=route


def main(cert,key):
    server=ThreadingHTTPServer(("0.0.0.0",8443),Handler)
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert,key)
    server.socket=tls.wrap_socket(server.socket,server_side=True)
    server.serve_forever()


if __name__=="__main__":
    main(*sys.argv[1:])
