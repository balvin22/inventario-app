import hashlib
import hmac
import secrets

# Parámetros de scrypt (se guardan junto al hash para poder subirlos en el futuro)
N, R, P = 2**14, 8, 1

def hash_password(password: str) -> str:
    sal = secrets.token_bytes(16)
    clave = hashlib.scrypt(password.encode(), salt=sal, n=N, r=R, p=P)
    return f"scrypt${N}${R}${P}${sal.hex()}${clave.hex()}"

def verificar_password(password: str, guardado: str) -> bool:
    _, n, r, p, sal, clave = guardado.split("$")
    calculada = hashlib.scrypt(password.encode(), salt=bytes.fromhex(sal), n=int(n), r=int(r), p=int(p))
    return hmac.compare_digest(calculada, bytes.fromhex(clave))

# Se compara contra este hash cuando el usuario no existe, para que la respuesta
# tarde lo mismo y no revele qué usuarios están registrados
HASH_FICTICIO = hash_password(secrets.token_hex(16))

def generar_token() -> str:
    return secrets.token_urlsafe(32)

def hash_token(token: str) -> str:
    """En la BD solo se guarda el hash: leerla no permite suplantar sesiones."""
    return hashlib.sha256(token.encode()).hexdigest()
