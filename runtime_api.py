"""Run the existing museum HTTP services on separate loopback ports."""
import argparse
from contextlib import ExitStack
from http.client import HTTPConnection
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from threading import Event, Thread

from desk.http import serve_desk
from handoff.server import serve_operations
from museum import JsonClient


def stop_server(server, thread):
    server.shutdown()
    thread.join()


def check_service(port, desk_ports):
    connection = HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request('GET', '/health')
        response = connection.getresponse()
        assert response.status == 200, response.status
        import json
        assert json.loads(response.read()) == {'status': 'ready', 'desks': desk_ports}
    finally:
        connection.close()
    client = JsonClient(port)
    roster = client.post('/open', shift_id='S01')['roster']
    assert set(roster['desks']) == set(desk_ports)
    for desk_id, desk_port in desk_ports.items():
        result = JsonClient(desk_port).post('/receipts', shift_id='S01')
        assert result == {'shift_id': 'S01', 'desk_id': desk_id, 'receipts': []}
    print('Opened S01 and queried both desk services.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True, choices=['127.0.0.1'])
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    stop = Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())

    with TemporaryDirectory(prefix='museum-api-') as temp, ExitStack() as services:
        root = Path(temp)
        desk_ports = {}
        operations = services.enter_context(serve_operations(root / 'operations.sqlite', desk_ports, args.port))
        desks = []
        for desk_id in ('A', 'B'):
            server = services.enter_context(serve_desk(root / f'{desk_id}.sqlite', desk_id, operations.server_port))
            desk_ports[desk_id] = server.server_port
            desks.append(server)

        class ReadyHandler(operations.RequestHandlerClass):
            def do_GET(self):
                if self.path == '/health':
                    self.reply(200, {'status': 'ready', 'desks': desk_ports})
                else:
                    self.send_error(404)

        operations.RequestHandlerClass = ReadyHandler
        for server in [*desks, operations]:
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
            thread.start()
            services.callback(stop_server, server, thread)
        if args.check:
            check_service(operations.server_port, desk_ports)
        else:
            stop.wait()


if __name__ == '__main__':
    main()
