import yaml
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
LAYOUT_FILE = BASE_DIR / "file_layout.yaml"


def load_layout():
    with open(LAYOUT_FILE, "r") as f:
        return yaml.safe_load(f)


def load_mapper_yaml(yaml_path):
    with open(yaml_path, "r") as f:
        return yaml.safe_load(f)


def get_yaml_mappers(category, layout, mapper_type="input"):
    mappers = []
    seen_files = set()
    category_layout = layout.get(category, {})

    for subfolder, expected in category_layout.items():
        yaml_key = f"yaml_{mapper_type}"
        filename = expected.get(yaml_key)

        if filename:
            path = DATA_DIR / category / subfolder / filename
            if path.exists():
                if str(path) not in seen_files:
                    mappers.append(path)
                    seen_files.add(str(path))
            else:
                path = DATA_DIR / category / filename
                if path.exists():
                    if str(path) not in seen_files:
                        mappers.append(path)
                        seen_files.add(str(path))

    return mappers


def get_data_and_mappers(category, layout, mapper_type="input"):
    pairs = []
    category_layout = layout.get(category, {})

    for subfolder, expected in category_layout.items():
        file_path = None

        for key, filename in expected.items():
            if key in ("xlsx", "csv"):
                path = DATA_DIR / category / subfolder / filename
                if path.exists():
                    file_path = path
                    break

        yaml_key = f"yaml_{mapper_type}"
        yaml_filename = expected.get(yaml_key)
        mapper_path = None
        if yaml_filename:
            candidate = DATA_DIR / category / subfolder / yaml_filename
            if candidate.exists():
                mapper_path = candidate
            else:
                candidate = DATA_DIR / category / yaml_filename
                if candidate.exists():
                    mapper_path = candidate

        if file_path and mapper_path:
            pairs.append((file_path, mapper_path))

    return pairs


def extract_data_and_mappers(mapper_type="input"):
    layout = load_layout()
    pub_files = get_data_and_mappers("publications", layout, mapper_type)
    pat_files = get_data_and_mappers("patents", layout, mapper_type)
    proj_files = get_data_and_mappers("projects", layout, mapper_type)
    return pat_files, proj_files, pub_files


def extract_yaml_mappers(mapper_type="input", load_content=False):
    layout = load_layout()
    pub_mappers = get_yaml_mappers("publications", layout, mapper_type)
    pat_mappers = get_yaml_mappers("patents", layout, mapper_type)
    proj_mappers = get_yaml_mappers("projects", layout, mapper_type)

    if load_content:
        pub_mappers = [load_mapper_yaml(p) for p in pub_mappers]
        pat_mappers = [load_mapper_yaml(p) for p in pat_mappers]
        proj_mappers = [load_mapper_yaml(p) for p in proj_mappers]

    return pat_mappers, proj_mappers, pub_mappers
