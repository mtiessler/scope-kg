// Clears all constraints, indexes, nodes and relationships

// Drop all constraints and indexes
CALL apoc.schema.assert({}, {}, true);

// Delete all nodes
CALL apoc.periodic.iterate(
  'MATCH (n) RETURN n',
  'DETACH DELETE n',
  {batchSize: 1000}
);
