ALTER TABLE requests ADD COLUMN news_token TEXT;
DROP TRIGGER apply_confirmation;
CREATE TRIGGER apply_confirmation AFTER UPDATE OF status ON requests
WHEN NEW.status = 'confirmed' AND OLD.status = 'pending'
BEGIN
    INSERT OR IGNORE INTO subscribers(email)
        SELECT NEW.email WHERE NEW.action = 'subscribe';
    UPDATE requests SET news_token = (SELECT news_token FROM subscribers WHERE email = NEW.email)
        WHERE token_hash = NEW.token_hash AND NEW.action = 'subscribe';
    DELETE FROM subscribers WHERE email = NEW.email AND NEW.action = 'unsubscribe';
    UPDATE requests SET status = 'closed'
        WHERE email = NEW.email AND token_hash != NEW.token_hash
          AND status IN ('pending', 'confirmed');
END;
