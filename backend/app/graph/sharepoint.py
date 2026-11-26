"""
Lectura de la bitácora de Excel vía Microsoft Graph API (client-credentials).

*** IMPORTANTE — pendiente de verificación en vivo ***
Este módulo está escrito siguiendo el patrón documentado por Microsoft para
client-credentials + Graph API (mismos endpoints, mismo formato de request
que usa cualquier app confidencial de Entra ID). NO se pudo probar en vivo
desde este entorno de trabajo: el sandbox donde se construyó tiene bloqueado
por política de red el tráfico saliente a login.microsoftonline.com y
graph.microsoft.com (se intentó y la conexión fue rechazada por el proxy de
salida, no es un problema de las credenciales ni del permiso otorgado por
TI). La primera vez que esto corra en el servidor real de Ángel (que sí debe
tener salida a internet normal) hay que confirmar que el token se obtiene y
que la descarga del archivo funciona — ver README.md, sección "Primera
verificación en el servidor real".

Permiso ya otorgado por TI (24-sep-2026): Sites.Selected, rol 'read', acotado
al sitio "OperacionesInovitz" completo — cubre toda la biblioteca
"Documentos", así que no importa si la ruta exacta del Excel cambia dentro
de ese sitio.
"""
import requests

from app.config import config


class GraphAPIError(RuntimeError):
    pass


def _get_app_token() -> str:
    """
    Client-credentials grant — no involucra a ningún usuario, es la propia
    aplicación autenticándose con su Client ID + Client Secret para leer el
    Excel en segundo plano (independiente de que un usuario esté o no con
    sesión iniciada).
    """
    if not config.entra.client_secret:
        raise GraphAPIError(
            "Falta ENTRA_CLIENT_SECRET en el entorno — no se puede pedir un "
            "token de aplicación. Revisa el .env del servidor."
        )
    token_url = f"{config.entra.authority}/oauth2/v2.0/token"
    resp = requests.post(
        token_url,
        data={
            "client_id": config.entra.client_id,
            "client_secret": config.entra.client_secret,
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise GraphAPIError(f"No se pudo obtener token de Graph API ({resp.status_code}): {resp.text[:500]}")
    return resp.json()["access_token"]


def download_excel(dest_path: str, drive_path: str = None) -> str:
    """
    Descarga el Excel de la bitácora a dest_path (ruta local en el servidor)
    vía Graph API, usando el Drive ID ya confirmado por TI. Regresa dest_path.

    drive_path: ruta dentro del drive; por default la de la bitácora de
    Conekta (config.sharepoint.conekta_excel_path). Cuando se sumen otras
    campañas, cada una pasa su propia ruta — el mismo permiso ya la cubre.
    """
    drive_path = drive_path or config.sharepoint.conekta_excel_path
    token = _get_app_token()
    headers = {"Authorization": f"Bearer {token}"}

    # 1) Metadata del archivo (para validar que existe y obtener su tamaño/fecha
    #    de modificación antes de descargar todo el contenido).
    meta_url = f"https://graph.microsoft.com/v1.0/drives/{config.sharepoint.drive_id}/root:/{drive_path}"
    meta_resp = requests.get(meta_url, headers=headers, timeout=30)
    if meta_resp.status_code != 200:
        raise GraphAPIError(
            f"No se encontró el archivo en SharePoint ({meta_resp.status_code}): "
            f"{meta_resp.text[:500]}. Ruta buscada: {drive_path!r}"
        )
    meta = meta_resp.json()

    # 2) Descarga del contenido real (@microsoft.graph.downloadUrl es una URL
    #    pre-firmada de corta duración, no necesita el header Authorization).
    download_url = meta.get("@microsoft.graph.downloadUrl")
    if not download_url:
        raise GraphAPIError("La respuesta de Graph no trajo @microsoft.graph.downloadUrl.")
    content_resp = requests.get(download_url, timeout=120)
    if content_resp.status_code != 200:
        raise GraphAPIError(f"No se pudo descargar el contenido del archivo ({content_resp.status_code}).")

    with open(dest_path, "wb") as f:
        f.write(content_resp.content)

    return dest_path


def file_meta(drive_path: str = None) -> dict:
    """Fecha de modificación, tamaño y etag de la bitácora en SharePoint (sin descargarla). Sirve para saber si alguien movió el archivo."""
    drive_path = drive_path or config.sharepoint.conekta_excel_path
    token = _get_app_token()
    url = f"https://graph.microsoft.com/v1.0/drives/{config.sharepoint.drive_id}/root:/{drive_path}?$select=lastModifiedDateTime,size,eTag,cTag"
    resp = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if resp.status_code != 200:
        raise GraphAPIError(f"No se pudo consultar el archivo en SharePoint ({resp.status_code}): {resp.text[:300]}")
    j = resp.json()
    return {"modificado": j.get("lastModifiedDateTime"), "size": j.get("size"), "etag": j.get("eTag") or j.get("cTag")}
