-- Runs once, when the Postgres volume is first created: the Postgres store tests empty their
-- tables, so they run in their own database, never in Jobler's.
CREATE DATABASE jobler_test;
