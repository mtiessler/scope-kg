from dataclasses import dataclass
from typing import Optional


@dataclass
class Relationship:
    type: str
    source: str
    target: str
    file: Optional[str] = None
