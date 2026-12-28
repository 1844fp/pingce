CREATE TABLE review_rubrics(review_id TEXT PRIMARY KEY REFERENCES reviews(id), rubric_version TEXT NOT NULL, body TEXT NOT NULL);
