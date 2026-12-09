"""
Comment by Quin
Local-first Python/SQLite save server. Python 3.11+, standard library only.

Build the frontend with `npm run build`, then `python server.py`.
The server deliberately binds to loopback and does not collect telemetry.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sqlite3
from contextlib import closing
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
MAX_SAVE_BYTES = 250_000
STATS = {"stress", "energy", "morale", "cash", "skill", "network", "prep", "reputation"}
STAGES = {"admissions", "choice", "event", "assessment", "report", "ended"}


def validate_payload(payload: Any) -> dict[str, Any]:
    """
    Comment by Yi
    Validates game data before allowing the data to be stored.
    checks the version of the save, player info, and required information. 
    makes sure that the values, save timestamp, and file sizes are valid
    Args:
        payload: the game data that needs to be validated expected data type is dictionary
    Returns:
        ValueError: if information does not meet requirements or is invalid
        payload: returns original game data if all checks pass
    """
    """Reject malformed data before it is stored. The TS client validates again on load."""
    if not isinstance(payload, dict) or not isinstance(payload.get("state"), dict):
        raise ValueError("Expected an object containing state and savedAt.")
    state = payload["state"]
    if state.get("version") != 1 or state.get("stage") not in STAGES:
        raise ValueError("Unsupported save version or stage.")
    if not isinstance(state.get("name"), str) or len(state["name"]) > 24:
        raise ValueError("Invalid player name.")
    if type(state.get("termIndex")) is not int or not 0 <= state["termIndex"] <= 13:
        raise ValueError("Invalid term index.")
    if type(state.get("week")) is not int or not 0 <= state["week"] <= 4:
        raise ValueError("Invalid week.")
    stats = state.get("stats")
    if not isinstance(stats, dict) or not STATS.issubset(stats):
        raise ValueError("Missing game stats.")
    for key in STATS:
        value = stats[key]
        if type(value) not in (int, float) or not (-100_000_000 <= value <= 100_000_000):
            raise ValueError("Invalid numeric stat.")
        if key != "cash" and not 0 <= value <= 100:
            raise ValueError("Stat outside its range.")
    if not isinstance(payload.get("savedAt"), str) or len(payload["savedAt"]) > 40:
        raise ValueError("Invalid save timestamp.")
    encoded = json.dumps(payload, allow_nan=False, ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_SAVE_BYTES:
        raise ValueError("Save is too large.")
    return payload


class SaveStore:
    """
    Comment by Sam
    class manages data using a sqlite database
    supports up to 3 save slots
    """
    
    def __init__(self, path: Path):
        """
        Comment by Sam
        initializes the save database, creates save table if needed
        Args:
            self: refers to the current instance of the Savestore class
            path: file pathway where SQlite database is stored
        Returns: None
        """
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS saves (slot INTEGER PRIMARY KEY CHECK(slot BETWEEN 1 AND 3), payload TEXT NOT NULL)")

    
    def connect(self) -> sqlite3.Connection:
        """
        Comment by Sam
        create and return a connection to database
        Args:
            self: refers to the current instance of the Savestore class
        Returns: 
            active SQlite database connection with 10 secound timeout
        """
        return sqlite3.connect(self.path, timeout=10)

    def put(self, slot: int, payload: dict[str, Any]) -> None:
        """
        Comment by Sam
        Validates and stores game data within a specific save slot
        if save slot has previous data, it is overwritten with the new payload
        Args:
            self: refers to the current instance of the Savestore class
            slot: the three save slots (int) 1,2,3
            payload: dictionary containing game save data
        Returns:
            ValueError: if slot number is not a valid int or if payload does not pass checks
        """
        if slot not in (1, 2, 3):
            raise ValueError("Choose save slot 1, 2, or 3.")
        validate_payload(payload)
        with closing(self.connect()) as db, db:
            db.execute("INSERT INTO saves(slot,payload) VALUES (?,?) ON CONFLICT(slot) DO UPDATE SET payload=excluded.payload", (slot, json.dumps(payload, allow_nan=False)))

    def all(self) -> dict[str, Any]:
        """
        Comment by Sam
        retrieves all saved game data from database
        Args: 
            self: refers to the current instance of the Savestore class
        Returns:
            returns a dict[str,any] mapping save slots as strings to their corresponding payload
        """
        with closing(self.connect()) as db:
            return {str(slot): json.loads(payload) for slot, payload in db.execute("SELECT slot,payload FROM saves ORDER BY slot")}


class GameServer(ThreadingHTTPServer):
    """
    Comment by Sam
    threaded request handler to help handle save data requests 
    prevents program from overloading and shutting down
    """
    daemon_threads = True

    def __init__(self, address: tuple[str, int], directory: Path, store: SaveStore):
        """
        Comment by Sam
        Initialises game server with address, files, and SaveStore
        uses custom Handler class
        Args: 
        address: A tuple containing server hostname and port
        directory: path to directory containing game files
        store: Savestore instance used to manage save data
        """
        self.directory = directory.resolve()
        self.store = store
        super().__init__(address, Handler)


class Handler(SimpleHTTPRequestHandler):
	""" 
	Comment by Sam
	handles incoming HTTP requests for the game
	"""
    server: GameServer

    def __init__(self, *args: Any, **kwargs: Any):
		""" 
		Comment by Sam
		initialises request handler using games server directory 
		retreives request and hands it onto the parent request handler
		Args: 
			*args: Positional arguments provided by HTTP server
			**Kwargs: Additional keyword arguments passed onto parent handler 
		"""
        super().__init__(*args, directory=str(args[2].directory), **kwargs)

    def end_headers(self) -> None:
         """ 	Comment by Sam
        Adds security and caching headers to the HTTP response.

        Prevents MIME-type sniffing, restricts referrer information to the
        same origin, and sets the cache policy based on whether the requested
        path is an API route. The completed headers are then sent using the
        parent request handler.

        Args: 
	        self: Refers to the current instance of the save store class.
        Returns:
            None.
        """

        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store" if self.path.startswith("/api/") else "no-cache")
        super().end_headers()

    def local_request(self) -> bool:
         """	Comment by Sam
        Checks whether the request comes from an allowed local origin.

        Verifies that the Host header refers to this server through either
        127.0.0.1 or localhost. If an Origin header is present, also verifies
        that it matches the request host.
        Args: 
	        self: Refers to the current instance of the save store class.

        Returns:
            bool: True if the request is local and has an allowed origin;
            otherwise, False after sending a forbidden response.
        """

        port = self.server.server_port
        host = self.headers.get("Host", "")
        if host not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self.reply(HTTPStatus.FORBIDDEN, {"error": "Localhost requests only."})
            return False
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{host}":
            self.reply(HTTPStatus.FORBIDDEN, {"error": "Cross-origin writes are not supported."})
            return False
        return True

    def reply(self, status: int, body: dict[str, Any]) -> None:
        """	Comment by Quin
        Sends an HTTP response with a JSON body.

        Args:
            status: The HTTP status code to send.
            body: The dictionary to serialize as JSON and send to the client.
	        self: Refers to the current instance of the save store class.

        Returns:
            None.
        If the body contains an unsupported value, such as
            NaN or infinity, raises ValueError.
        If the body contains an object that cannot be
            serialized to JSON, raises TypeError.
        """

        data = json.dumps(body, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        """
        Comment by Sam
        Handles GET requests for API endpoints and static files.

        Args: 
            self: Refers to the current instance of the save store class.
        Responds to the health endpoint with service information and to the
        saves endpoint with all stored save data. Unknown API routes receive
        a not-found response. Non-API requests are handled by the parent
        request handler.

        Returns:
            None.
        """

        if not self.local_request():
            return
        route = urlsplit(self.path).path
        if route == "/api/health":
            self.reply(HTTPStatus.OK, {"service": "waterloo-life", "version": 1, "storage": "sqlite"})
        elif route == "/api/saves":
            self.reply(HTTPStatus.OK, self.server.store.all())
        elif route.startswith("/api/"):
            self.reply(HTTPStatus.NOT_FOUND, {"error": "Unknown API route."})
        else:
            super().do_GET()

    def do_PUT(self) -> None:
        """
        Comment by Sam
        Handles a PUT request to store game-save data.

        Args: 
            self: Refers to the current instance of the save store class.
        Accepts local requests to one of the three save-slot routes, validates
        that the request contains JSON within the permitted size limit, and
        stores the decoded data in the corresponding save slot.

        Returns:
            None.
        """

        if not self.local_request():
            return
        route = urlsplit(self.path).path
        if route not in {"/api/saves/1", "/api/saves/2", "/api/saves/3"}:
            self.reply(HTTPStatus.NOT_FOUND, {"error": "Choose save slot 1, 2, or 3."})
            return
        if self.headers.get_content_type() != "application/json":
            self.reply(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Use application/json."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_SAVE_BYTES:
                self.reply(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Save must be between 1 and 250,000 bytes."})
                return
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self.server.store.put(int(route.rsplit("/", 1)[1]), payload)
        except (ValueError, UnicodeError) as error:
            self.reply(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        self.reply(HTTPStatus.OK, {"saved": True})

    def list_directory(self, path: str) -> None:
        """
        Comment by Sam
        Rejects requests to list the contents of a directory.

        Args:
            path: The path of the directory requested by the client.
	        self: Refers to the current instance of the save store class.

        Returns:
            None.
        """

        self.send_error(HTTPStatus.NOT_FOUND, "Directory listing is disabled.")


def main() -> None:
    """
    Comment by Yi
    Parses command-line options for the server port, save-data directory,
    and frontend directory. Verifies that the frontend has been built,
    configures the JavaScript MIME type, and runs the server until it is
    interrupted.

    Command-line options:
        --port: Port on which to run the server. Defaults to 8790.
        --data-dir: Directory used to store the SQLite save database.
        --directory: Directory containing the frontend build files.

    Returns:
        None. However:
        If the frontend directory does not contain index.html, SystemExit is raised. 
    """

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--data-dir", type=Path, default=ROOT / ".data")
    parser.add_argument("--directory", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if not (args.directory / "index.html").is_file():
        parser.error("Frontend build missing. Run npm install && npm run build first.")
    mimetypes.add_type("text/javascript", ".js")
    server = GameServer(("127.0.0.1", args.port), args.directory, SaveStore(args.data_dir / "saves.sqlite3"))
    print(f"Waterloo Engineering Life: http://127.0.0.1:{server.server_port}/", flush=True)
    print(f"Python + SQLite saves: {args.data_dir.resolve()}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
