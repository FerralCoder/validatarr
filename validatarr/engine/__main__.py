"""Entry point for `python -m validatarr.engine`, the `validatarr` console
script, and the packaged executable (see packaging/validatarr.spec).
"""

from __future__ import annotations

import uvicorn

from validatarr.engine.api.main import create_app
from validatarr.engine.config import load_or_initialize_config


def main() -> None:
    config = load_or_initialize_config()
    app = create_app(config)
    uvicorn.run(app, host="127.0.0.1", port=config.engine.port)


if __name__ == "__main__":
    main()
