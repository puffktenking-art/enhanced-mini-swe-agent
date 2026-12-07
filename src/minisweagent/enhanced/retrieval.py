"""Compatibility entry point; B 4.2 implementation lives in repository."""

from .repository.retrieval import *  # noqa: F403
from .repository.retrieval import main

if __name__ == "__main__":
    main()
