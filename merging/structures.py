from collections import defaultdict


class UnionFind:
    """Disjoint set union for clustering_berttopic."""
    def __init__(self, n):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            self.parent[ra] = rb
        elif self.rank[ra] > self.rank[rb]:
            self.parent[rb] = ra
        else:
            self.parent[rb] = ra
            self.rank[ra] += 1

    def get_groups(self):
        groups = defaultdict(list)
        for i in range(len(self.parent)):
            groups[self.find(i)].append(i)
        return [g for g in groups.values() if len(g) > 1]


class IDRegistry:
    """Assign globally unique sequential integer IDs to entities."""
    def __init__(self):
        self.registries = {}
        self.global_counter = 1

    def get_or_create_id(self, label, uid):
        if label not in self.registries:
            self.registries[label] = {}
        if uid not in self.registries[label]:
            self.registries[label][uid] = self.global_counter
            self.global_counter += 1
        return self.registries[label][uid]

    def get_id(self, label, uid):
        if label not in self.registries:
            return None
        return self.registries[label].get(uid)

    def get_uid_to_id_map(self, label):
        return self.registries.get(label, {})

    def get_current_count(self):
        return self.global_counter - 1
