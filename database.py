# -*- coding: utf- -*-

import sqlite
from typing import Dict, List

class Database:
    def __init__(self, db_path: str):
        self.conn = sqlite.connect(db_path)
        self.cursor = self.conn.cursor()
        self.create_tables()

    def create_tables(self):
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY,
                character_id INTEGER,
                user_id INTEGER,
                conversation TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY,
                conversation_id INTEGER,
                memory TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self.cursor.execute('''
            CREATE TABLE IF NOT EXISTS memory_importance (
                id INTEGER PRIMARY KEY,
                memory_id INTEGER,
                importance REAL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        self.conn.commit()

    def insert_conversation(self, character_id: int, user_id: int, conversation: str):
        self.cursor