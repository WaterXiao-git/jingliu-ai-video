"""Repository-root entry point for the independently installable autopilot skill."""
from pathlib import Path
import runpy

if __name__ == '__main__':
    runpy.run_path(str(Path(__file__).resolve().parents[1] / '.agents/skills/jingliu-video/scripts/jingliu_autopilot.py'), run_name='__main__')
