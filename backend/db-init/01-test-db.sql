-- Runs once, on first start of an empty volume.
-- Separate database for pytest so tests never touch dev data.
CREATE DATABASE obramap_test OWNER obramap;
\connect obramap
CREATE EXTENSION IF NOT EXISTS postgis;
\connect obramap_test
CREATE EXTENSION IF NOT EXISTS postgis;
