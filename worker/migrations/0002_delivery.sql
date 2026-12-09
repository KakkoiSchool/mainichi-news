ALTER TABLE subscribers ADD COLUMN news_token TEXT;
ALTER TABLE subscribers ADD COLUMN unsubscribe_token TEXT;
UPDATE subscribers SET news_token = lower(hex(randomblob(32))),
    unsubscribe_token = lower(hex(randomblob(32)));
CREATE UNIQUE INDEX subscribers_news_token ON subscribers(news_token);
CREATE UNIQUE INDEX subscribers_unsubscribe_token ON subscribers(unsubscribe_token);
CREATE TRIGGER provision_delivery_tokens AFTER INSERT ON subscribers
BEGIN
    UPDATE subscribers SET news_token = lower(hex(randomblob(32))),
        unsubscribe_token = lower(hex(randomblob(32))) WHERE email = NEW.email;
END;
CREATE TABLE daily_digest (
    id INTEGER PRIMARY KEY CHECK (id = 1), day TEXT NOT NULL,
    subject TEXT NOT NULL, markdown TEXT NOT NULL
);
CREATE TABLE requested_delivery (
    news_token TEXT PRIMARY KEY, day TEXT NOT NULL
);
