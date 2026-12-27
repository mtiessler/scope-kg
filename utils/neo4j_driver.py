from neo4j import GraphDatabase
import pandas as pd
import os


class Neo4jDatabase:
    def __init__(self, uri, auth):
        self.driver = GraphDatabase.driver(uri, auth=auth)

    def close(self):
        self.driver.close()

    def add_node(self, label, properties):
        """
        Adds a node to the database with the given label and properties.

        :param label: Label for the node
        :param properties: Dictionary of properties for the node
        """
        query = f"CREATE (n:{label} {{ {', '.join([f'{k}: ${k}' for k in properties.keys()])} }})"
        with self.driver.session() as session:
            session.run(query, **properties)

    def add_relationship(self, start_node, end_node, relationship_type, properties=None):
        if properties:
            props = ', '.join([f'{k}: ${k}' for k in properties.keys()])
            query = f"""
            MATCH (a), (b)
            WHERE a.id = $start_id AND b.id = $end_id
            CREATE (a)-[r:{relationship_type} {{ {props} }}]->(b)
            """
        else:
            query = f"""
            MATCH (a), (b)
            WHERE a.id = $start_id AND b.id = $end_id
            CREATE (a)-[:{relationship_type}]->(b)
            """

        # If nodes are passed directly, get their IDs
        start_id = start_node.get('id') if isinstance(start_node, dict) else start_node
        end_id = end_node.get('id') if isinstance(end_node, dict) else end_node

        params = {
            'start_id': start_id,
            'end_id': end_id,
            **(properties or {})
        }

        with self.driver.session() as session:
            session.run(query, **params)

    def add_relationship_with_code(self, start_node, end_node, relationship_type, properties=None):
        if properties:
            props = ', '.join([f'{k}: ${k}' for k in properties.keys()])
            query = f"""
            MATCH (a), (b)
            WHERE a.code = $start_code AND b.code = $end_code
            CREATE (a)-[r:{relationship_type} {{ {props} }}]->(b)
            """
        else:
            query = f"""
            MATCH (a), (b)
            WHERE a.code = $start_code AND b.code = $end_code
            CREATE (a)-[:{relationship_type}]->(b)
            """

        # If nodes are passed directly, get their codes
        start_code = start_node.get('code') if isinstance(start_node, dict) else start_node
        end_code = end_node.get('code') if isinstance(end_node, dict) else end_node

        params = {
            'start_code': start_code,
            'end_code': end_code,
            **(properties or {})
        }

        with self.driver.session() as session:
            session.run(query, **params)

    def clear_database(self):
        """
        Clears the entire database by deleting all nodes and relationships.
        """
        query = """
            CALL apoc.periodic.iterate(
            'MATCH (n) RETURN n',
            'DETACH DELETE n',
            {batchSize: 1000}
        )
        """
        with self.driver.session() as session:
            session.run(query)

    def node_exists(self, id):
        """
        Checks if a node with the given ID exists in the database.
        :param id: ID of the node
        :return: True if the node exists, False otherwise
        """
        query = f"MATCH (n) WHERE n.id = $id RETURN COUNT(n) > 0 AS exists"
        with self.driver.session() as session:
            result = session.run(query, id=id)
            return result.single()["exists"]

    def relationship_exists(self, start_id, end_id, relationship_type=None):
        """
        Check if a relationship exists between nodes with given IDs.

        :param start_id: ID of the start node
        :param end_id: ID of the end node
        :param relationship_type: Type of relationship to check (optional)
        :return: True if relationship exists, False otherwise
        """
        if relationship_type:
            query = """
            MATCH (a)-[r:%s]->(b)
            WHERE a.id = $start_id AND b.id = $end_id
            RETURN COUNT(r) > 0 AS exists
            """ % relationship_type
        else:
            query = """
            MATCH (a)-[r]->(b)
            WHERE a.id = $start_id AND b.id = $end_id
            RETURN COUNT(r) > 0 AS exists
            """

        with self.driver.session() as session:
            result = session.run(query, start_id=start_id, end_id=end_id)
            return result.single()[0]

    def add_relationship_if_not_exists(self, start_node, end_node, relationship_type, properties=None):
        """
        Adds a relationship between two nodes if it does not already exist. 
        :param start_node: The start node or its ID
        :param end_node: The end node or its ID
        :param relationship_type: Type of relationship to create
        :param properties: Properties for the relationship (optional)
        """
        # Get IDs from nodes if nodes are passed
        start_id = start_node.get('id') if isinstance(start_node, dict) else start_node
        end_id = end_node.get('id') if isinstance(end_node, dict) else end_node

        if properties:
            props = ', '.join([f'{k}: ${k}' for k in properties.keys()])
            query = f"""
            MATCH (a), (b)
            WHERE a.id = $start_id AND b.id = $end_id
            MERGE (a)-[r:{relationship_type} {{ {props} }}]->(b)
            """
        else:
            query = f"""
            MATCH (a), (b)
            WHERE a.id = $start_id AND b.id = $end_id
            MERGE (a)-[r:{relationship_type}]->(b)
            """

        params = {
            'start_id': start_id,
            'end_id': end_id,
            **(properties or {})
        }
        with self.driver.session() as session:
            session.run(query, **params)

    def is_database_running(self):
        """
        Check if the Neo4j database is running.
        :return: True if the database is running, False otherwise
        """
        try:
            with self.driver.session() as session:
                session.run("RETURN 1")
            return True
        except Exception as e:
            print(f"Database connection error: {e}")
            return False

    def add_relation_to_author_by_name(self, first_name, last_name, to_id, relationship_type, properties=None):
        """
        Adds a relationship to an author node by their name from the to_id node.

        :param first_name: First name of the author to find 
        :param last_name: Last name of the author to find 
        :param to_id: ID of the target node 
        :param relationship_type: Type of relationship to create
        :param properties: Properties for the relationship (optional)
        """
        if len(first_name) == 2 and first_name.endswith('.'):
            first_name_condition = "a.first_name STARTS WITH $first_name"
            params = {
                'first_name': first_name,
                'last_name': last_name,
                'to_id': to_id,
                **(properties or {})
            }
        else:
            first_name_condition = "a.first_name = $first_name"
            params = {
                'first_name': first_name,
                'last_name': last_name,
                'to_id': to_id,
                **(properties or {})
            }

        if properties:
            props = ', '.join([f'{k}: ${k}' for k in properties.keys()])
            query = f"""
            MATCH (a), (b)
            WHERE {first_name_condition} AND a.last_name = $last_name AND b.id = $to_id
            CREATE (a)-[r:{relationship_type} {{ {props} }}]->(b)
            """
        else:
            query = f"""
            MATCH (a), (b)
            WHERE {first_name_condition} AND a.last_name = $last_name AND b.id = $to_id
            CREATE (a)-[:{relationship_type}]->(b)
            """

        with self.driver.session() as session:
            session.run(query, **params)

    def execute_query(self, query, parameters=None):
        """
        Executes a Cypher query against the database.

        :param query: Cypher query to execute
        :param parameters: Parameters for the query (optional)
        :return: Result of the query execution
        """
        with self.driver.session() as session:
            result = session.run(query, parameters or {})
            return result

    def _create_nodes_tx_fn(self, tx, nodes_list, label):
        # The Cypher query for bulk creation
        # NOTE: f-string for the label is safe IF label is a controlled, constant string.
        # If label could be arbitrary user input, this is a Cypher injection risk.
        # For dynamic labels from untrusted sources, use APOC or build query differently.
        query = (
            f"UNWIND $nodes_list AS properties "
            f"CREATE (n:{label}) "  # Create a node with the specified label
            f"SET n = properties "  # Efficiently sets all properties from the map
            f"RETURN count(n) AS nodes_created"
        )

        result = tx.run(query, nodes_list=nodes_list)
        return result.single()["nodes_created"]

    def bulk_add_nodes(self, nodes_props_list, label):
        if not nodes_props_list:
            print("No nodes to add.")
            return 0

        with self.driver.session() as session:
            created_count = session.execute_write(
                self._create_nodes_tx_fn,
                nodes_list=nodes_props_list,
                label=label
            )
            return created_count

    def create_nodes_csv(self, nodes_to_create_props, node_label):
        try:
            # Optional: Add a unique constraint if 'id' should be unique for Person nodes
            # This is crucial if you plan to use MERGE later to avoid duplicates.
            # Save nodes to a CSV file for import
            df = pd.DataFrame(nodes_to_create_props)
            # Ensure target folder exists (neo4j/import/data)
            output_dir = os.path.join("neo4j", "import", "data")
            os.makedirs(output_dir, exist_ok=True)

            # Save inside neo4j/import/data
            csv_file = os.path.join(output_dir, f"{node_label}_nodes.csv")
            df.to_csv(csv_file, index=False, mode='w')

            print(f"Nodes saved to {csv_file} for import.")
        except Exception as e:
            print(f"An error occurred: {e}")
            return 0

    def _create_relationships_tx_fn(self, tx, relationships_list, relationship_type=None):
        """
        Transaction function to create relationships in bulk.
        """
        # Guard against empty list
        if not relationships_list:
            print("Warning: Empty relationships list passed to _create_relationships_tx_fn")
            return 0

        # Get relationship type if not provided
        if relationship_type is None:
            relationship_type = relationships_list[0].get('type', 'RELATED_TO')
            print(f"Using relationship type: {relationship_type}")

        # Check for node existence before creating relationships
        check_query = """
        UNWIND $relationships_list AS rel
        OPTIONAL MATCH (start) WHERE start.id = rel.start_id
        OPTIONAL MATCH (end) WHERE end.id = rel.end_id
        RETURN 
            rel.start_id AS start_id,
            rel.end_id AS end_id, 
            CASE WHEN start IS NULL THEN false ELSE true END AS start_exists,
            CASE WHEN end IS NULL THEN false ELSE true END AS end_exists
        """

        check_result = tx.run(check_query, relationships_list=relationships_list).data()

        # Report missing nodes
        missing_start_nodes = [r['start_id'] for r in check_result if not r['start_exists']]
        missing_end_nodes = [r['end_id'] for r in check_result if not r['end_exists']]

        if missing_start_nodes:
            print(f"Warning: {len(missing_start_nodes)} start nodes don't exist. First few: {missing_start_nodes[:5]}")
        if missing_end_nodes:
            print(f"Warning: {len(missing_end_nodes)} end nodes don't exist. First few: {missing_end_nodes[:5]}")

        # Only include relationships where both nodes exist
        valid_relationships = []
        for i, rel in enumerate(relationships_list):
            if check_result[i]['start_exists'] and check_result[i]['end_exists']:
                valid_relationships.append(rel)

        print(f"Found {len(valid_relationships)}/{len(relationships_list)} valid relationships")

        if not valid_relationships:
            return 0

        # Create relationships with explicit error handling
        try:
            query = (
                "UNWIND $relationships_list AS rel "
                "MATCH (start) WHERE start.id = rel.start_id "
                "MATCH (end) WHERE end.id = rel.end_id "
                f"CREATE (start)-[r:{relationship_type}]->(end) "
                "SET r = rel.properties "
                "RETURN count(r) AS relationships_created"
            )

            result = tx.run(query, relationships_list=valid_relationships)
            created_count = result.single()["relationships_created"]
            print(f"Successfully created {created_count} relationships of type {relationship_type}")
            return created_count
        except Exception as e:
            print(f"Error creating relationships: {e}")
            # Let's see the data that caused the problem
            if valid_relationships:
                print(f"Sample relationship data: {valid_relationships[0]}")
            raise

    def create_relationships_csv(self, relationships_list, node1_label, node2_label):
        # Convert your relationships list to a CSV file
        df = pd.DataFrame([{
            'start_id': r['start_id'],
            'end_id': r['end_id'],
            'type': r['type'],
            **r.get('properties', {})
        } for r in relationships_list])

        output_dir = os.path.join("neo4j", "import", "data")
        os.makedirs(output_dir, exist_ok=True)

        csv_file = os.path.join(output_dir, f"{node1_label}_{node2_label}_relationships.csv")
        df.to_csv(csv_file, index=False, mode='w')
