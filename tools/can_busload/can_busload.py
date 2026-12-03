#!/usr/bin/env python3
"""Entry point: python can_busload.py analyze <files...> | template"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from canbusload.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
