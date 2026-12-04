"""合言葉で暗号化・復号する（AES-GCM、鍵は PBKDF2-SHA256 で合言葉から作る）。

まとめページ（ブラウザの WebCrypto）でも同じ方式で復号できる。
"""
import base64
import json
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 310000


def _key(password, salt, iterations):
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


def encrypt(obj, password):
    salt, iv = os.urandom(16), os.urandom(12)
    plain = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(_key(password, salt, ITERATIONS)).encrypt(iv, plain, None)
    b = lambda x: base64.b64encode(x).decode("ascii")  # noqa: E731
    return {"v": 1, "iter": ITERATIONS, "salt": b(salt), "iv": b(iv), "ct": b(ct)}


def decrypt(box, password):
    d = base64.b64decode
    plain = AESGCM(_key(password, d(box["salt"]), int(box["iter"]))).decrypt(d(box["iv"]), d(box["ct"]), None)
    return json.loads(plain.decode("utf-8"))


def load(path, password):
    """暗号化ファイルを読む。ない・合言葉が違うときは None。"""
    try:
        with open(path, encoding="utf-8") as f:
            box = json.load(f)
    except FileNotFoundError:
        return None
    try:
        return decrypt(box, password)
    except Exception:
        print(f"{os.path.basename(path)} を今の合言葉で開けませんでした（合言葉を変えた？）。作り直します")
        return None


def save_if_changed(path, obj, password, old=None):
    """中身が変わったときだけ書き込む（毎回書くと暗号文が変わって無駄なコミットになるため）。"""
    if old is not None and old == obj:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(encrypt(obj, password), f, separators=(",", ":"))
        f.write("\n")
    return True
