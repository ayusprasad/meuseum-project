"""Isolated API server used only by bench_performance.py."""
import argparse
import cProfile
from contextlib import asynccontextmanager
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--profile', type=Path, required=True)
    args = parser.parse_args()

    import backend.app.main as app_module

    original_lifespan = app_module.app.router.lifespan_context
    profile = cProfile.Profile()

    @asynccontextmanager
    async def profiled_lifespan(app):
        profile.enable()
        async with original_lifespan(app) as context:
            profile.disable()
            profile.dump_stats(str(args.profile))
            yield context

    app_module.app.router.lifespan_context = profiled_lifespan
    import uvicorn
    uvicorn.run(app_module.app, host='127.0.0.1', port=args.port, log_level='warning')


if __name__ == '__main__':
    main()
