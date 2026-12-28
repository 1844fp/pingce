CREATE TABLE instance_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1), profile TEXT NOT NULL CHECK(profile IN ('hub','writing','data')));
