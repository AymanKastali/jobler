-- Runs once, when the Postgres volume is first created: Langfuse keeps its data in its own
-- database on the same server, next to Jobler's.
CREATE DATABASE langfuse;
