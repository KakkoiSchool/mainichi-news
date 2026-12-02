CREATE TABLE subscribers (email TEXT PRIMARY KEY);
CREATE TABLE requests (
    token_hash TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('subscribe', 'unsubscribe')),
    expires INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'confirmed', 'closed'))
);
CREATE INDEX requests_email_expiry ON requests(email, expires);
CREATE INDEX requests_expiry ON requests(expires);

CREATE TRIGGER apply_confirmation AFTER UPDATE OF status ON requests
WHEN NEW.status = 'confirmed' AND OLD.status = 'pending'
BEGIN
    INSERT OR IGNORE INTO subscribers(email)
        SELECT NEW.email WHERE NEW.action = 'subscribe';
    DELETE FROM subscribers WHERE email = NEW.email AND NEW.action = 'unsubscribe';
    UPDATE requests SET status = 'closed'
        WHERE email = NEW.email AND expires <= NEW.expires AND status = 'pending';
END;
