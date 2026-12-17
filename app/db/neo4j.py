from neo4j import AsyncGraphDatabase


def create_driver(uri: str, user: str, password: str):
    return AsyncGraphDatabase.driver(uri, auth=(user, password))
