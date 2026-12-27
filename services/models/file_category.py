from dataclasses import dataclass
from typing import List, Dict

@dataclass
class FileCategory:
    files: List[str]
    mappings: Dict[str, str]

