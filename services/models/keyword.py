from dataclasses import dataclass
from typing import Optional


@dataclass
class Keyword:
    term: str
    file: Optional[str] = None
