"""Password, session, personal access token and single-use pairing primitives."""
import hashlib
import hmac
import os
import re
import secrets
import stat
import tempfile

from .db import Problem, now

ROUNDS = 600_000
SESSION_TTL = 12 * 3600
DAY = 86400
DENIED = "没有此操作的权限。"


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def encode_password(password, salt=None, rounds=ROUNDS):
    salt = salt or secrets.token_hex(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), rounds)
    return "%d:%s:%s" % (rounds, salt, key.hex())


def verify(password, saved):
    if not isinstance(password, str) or len(password) > 256:
        return False
    rounds, salt, _ = saved.split(":")
    return hmac.compare_digest(encode_password(password, salt, int(rounds)), saved)


def require(obj, name, maximum=256):
    value = obj.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise Problem("%s 必须是非空文本，最多 %d 个字符。" % (name, maximum))
    return value


def revoke_user(db, uid):
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.execute("DELETE FROM keys WHERE user_id=?", (uid,))


def validate_password(value):
    if (not isinstance(value, str) or len(value.strip()) < 12 or len(value) > 256
            or len(set(value)) < 6 or not value.isprintable()):
        raise ValueError("管理员密码应为 12–256 个可打印字符，至少含 6 种不同字符。")


def managed_secret(path, saved=None, old=None):
    """Recognize a generated password by checking it against this account.
    Never follow links or treat an arbitrary existing pass.txt as our own.
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 26
            or getattr(info, "st_file_attributes", 0) & 0x400):
        return False
    with path.open("rb") as stream:
        raw = stream.read(27)
    if not re.fullmatch(rb"[A-Za-z0-9_-]{24}\r?\n?", raw):
        return False
    value = raw.rstrip(b"\r\n")
    if old is not None:
        return hmac.compare_digest(value, old.encode("utf-8"))
    return bool(saved and verify(value.decode("ascii"), saved))


def save_random(path, password, replace):
    """Write 0600, exclusively on first use; rotate atomically on reset."""
    raw = (password + "\n").encode("ascii")
    if replace:
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=".pass-", suffix=".tmp")
    else:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise ValueError("已有其他 pass.txt，未覆盖。请先移走该文件或指定 --password。")
        name = str(path)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        if replace:
            os.replace(name, str(path))
    except BaseException:
        os.unlink(name)
        raise


def make_admin(db, reset=False, password=None, pass_file=None):
    user = db.execute("SELECT id,password FROM users WHERE name='admin'").fetchone()
    if password is not None:
        validate_password(password)
    if user and not reset and (password is None or verify(password, user["password"])):
        return None  # Repeated launches must not invalidate sessions or Harness tokens.
    generated = password is None
    if generated:
        password = secrets.token_urlsafe(18)
    encoded = encode_password(password)
    if user:
        revoke_user(db, user["id"])
        db.execute("UPDATE users SET password=?,active=1 WHERE id=?", (encoded, user["id"]))
    else:
        db.execute("INSERT INTO users(name,password,admin,created) VALUES('admin',?,1,?)",
                   (encoded, now()))
    if pass_file is not None:
        ours = bool(user and managed_secret(pass_file, saved=user["password"]))
        if generated:
            save_random(pass_file, password, ours)
        elif ours:
            pass_file.unlink()
    return password


def login(db, data):
    name = require(data, "name", 40).strip()
    password = require(data, "password")
    user = db.execute("SELECT * FROM users WHERE name=?", (name,)).fetchone()
    # Do comparable work on a miss. Never disclose whether an account exists.
    saved = user["password"] if user else "%d:%s:%s" % (ROUNDS, "00"*16, "00"*32)
    if not verify(password, saved) or not user or not user["active"]:
        raise Problem("账号或密码错误，或账号已停用。", 401)
    sid = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    db.execute("INSERT INTO sessions VALUES(?,?,?)",
               (digest(sid), user["id"], now() + SESSION_TTL))
    return identity(user, "web"), sid


def identity(row, scope):
    return dict(id=row["id"], name=row["name"], admin=bool(row["admin"] and scope == "web"),
                scope=scope)


def authenticate(db, sid, bearer):
    if bearer is not None:
        if not re.fullmatch(r"kd_[A-Za-z0-9_-]{43}", bearer):
            raise Problem("Token 格式错误。", 401)
        row = db.execute("""SELECT u.*,k.scope FROM keys k JOIN users u ON k.user_id=u.id
                            WHERE k.digest=? AND k.expires>? AND u.active=1""",
                         (digest(bearer), now())).fetchone()
        if row:
            return identity(row, row["scope"])
        raise Problem("Token 已过期、已撤销或不正确，请重新接入。", 401)
    if sid:
        row = db.execute("""SELECT u.* FROM sessions s JOIN users u ON s.user_id=u.id
                            WHERE s.digest=? AND s.expires>? AND u.active=1""",
                         (digest(sid), now())).fetchone()
        if row:
            return identity(row, "web")
    raise Problem("请先登录。", 401)


def change_password(db, who, data, pass_file=None):
    old = require(data, "old")
    new = require(data, "password")
    user = db.execute("SELECT * FROM users WHERE id=?", (who["id"],)).fetchone()
    if not verify(old, user["password"]):
        raise Problem("当前密码不正确。")
    if len(new.strip()) < 12 or len(set(new)) < 6 or not new.isprintable() or new == old:
        raise Problem("请设置与旧密码不同的强密码，至少 12 位且含 6 种不同字符。")
    db.execute("UPDATE users SET password=? WHERE id=?", (encode_password(new), who["id"]))
    revoke_user(db, who["id"])
    if who["admin"] and pass_file is not None and managed_secret(pass_file, old=old):
        pass_file.unlink()
    return {"ok": True}


def users(db):
    return [dict(row) for row in db.execute(
        """SELECT u.id,u.name,u.active,u.admin,u.created,count(n.id) AS notes
           FROM users u LEFT JOIN notes n ON n.owner=u.id GROUP BY u.id ORDER BY u.id""")]


def manage_user(db, data, uid=None):
    if uid is None:
        name = require(data, "name", 32).strip()
        if not re.fullmatch(r"[\w.-]{2,32}", name) or not any(c.isalnum() for c in name):
            raise Problem("账号请用 2–32 位中英文、数字、下划线、点或短横线。")
        if db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
            raise Problem("账号已存在。", 409)
        password = secrets.token_urlsafe(18)
        uid = db.execute("INSERT INTO users(name,password,created) VALUES(?,?,?)",
                         (name, encode_password(password), now())).lastrowid
        return {"id": uid, "name": name, "password": password}
    row = db.execute("SELECT * FROM users WHERE id=? AND admin=0", (uid,)).fetchone()
    if not row:
        raise Problem("未找到该队员。", 404)
    action = data.get("action")
    if action == "reset":
        password = secrets.token_urlsafe(18)
        db.execute("UPDATE users SET password=? WHERE id=?", (encode_password(password), uid))
        revoke_user(db, uid)
        return {"id": uid, "name": row["name"], "password": password}
    if action not in ("disable", "enable"):
        raise Problem("未知的账号操作。")
    db.execute("UPDATE users SET active=? WHERE id=?", (int(action == "enable"), uid))
    if action == "disable":
        revoke_user(db, uid)
    return {"ok": True}


def list_keys(db, who):
    rows = db.execute("""SELECT k.id,u.name AS owner,k.label,k.scope,k.created,k.expires,
                        k.claim_until,k.ticket IS NOT NULL AS pairing
                        FROM keys k JOIN users u ON u.id=k.user_id WHERE k.user_id=? OR ?
                        ORDER BY k.id DESC""", (who["id"], who["admin"]))
    return [dict(row) for row in rows]


def new_key(db, who, data):
    scope = data.get("scope")
    days = data.get("days", 30)
    mode = data.get("mode", "pair")
    if scope not in ("read", "submit") or mode not in ("pair", "token"):
        raise Problem("请选择用途与接入方式。")
    if type(days) is not int or not 1 <= days <= 365:
        raise Problem("有效期为 1–365 天。")
    label = require(data, "label", 50).strip()
    if not label.isprintable():
        raise Problem("名称中含有控制字符。")
    count = db.execute("SELECT count(*) FROM keys WHERE user_id=?", (who["id"],)).fetchone()[0]
    if count >= 100:
        raise Problem("请先撤销不使用的接入凭据。")
    ticket = "pair_" + secrets.token_urlsafe(24) if mode == "pair" else None
    token = None if ticket else "kd_" + secrets.token_urlsafe(32)
    start = now()
    expires = start + days * DAY
    until = min(start + DAY, expires) if ticket else None
    kid = db.execute("""INSERT INTO keys(user_id,label,scope,digest,ticket,claim_until,created,expires)
                        VALUES(?,?,?,?,?,?,?,?)""",
                     (who["id"], label, scope, digest(token) if token else None,
                      digest(ticket) if ticket else None, until, start, expires)).lastrowid
    return dict(id=kid, scope=scope, expires=expires, token=token, ticket=ticket, claim_until=until)


def claim(db, data):
    ticket = require(data, "ticket", 64)
    ts = now()
    row = db.execute("""SELECT k.id,k.scope,k.expires FROM keys k JOIN users u ON u.id=k.user_id
                        WHERE ticket=? AND claim_until>? AND expires>? AND u.active=1""",
                     (digest(ticket), ts, ts)).fetchone()
    if not row:
        raise Problem("配对码无效、已用或已过期，请在网页重新生成。", 401)
    token = "kd_" + secrets.token_urlsafe(32)
    db.execute("UPDATE keys SET digest=?,ticket=NULL,claim_until=NULL WHERE id=?",
               (digest(token), row["id"]))
    return dict(token=token, scope=row["scope"], expires=row["expires"])


def revoke_key(db, who, kid):
    n = db.execute("DELETE FROM keys WHERE id=? AND (user_id=? OR ?)",
                   (kid, who["id"], who["admin"])).rowcount
    if n == 0:
        raise Problem("未找到接入凭据。", 404)
    return {"ok": True}
