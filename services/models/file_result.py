from dataclasses import dataclass, field
from typing import List, Any

@dataclass
class FileResult:
    file: str
    entities: List[Any] = field(default_factory=list)
    relationships: List[Any] = field(default_factory=list)
