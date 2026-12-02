"""
Control de accesos y perfiles — Dashboard Operativo Inovitz.

Contexto (ver plan-automatizacion-login.md para el detalle completo):
- QUIÉN puede iniciar sesión ya lo filtra Entra ID (grupo de seguridad
  "Dashboard Inovitz - Acceso" + appRoleAssignmentRequired=True, configurado
  por TI el 24-sep-2026). Si alguien no está en ese grupo, ni siquiera llega
  a esta aplicación — Entra ID lo rechaza antes.
- CON QUÉ PERFIL entra (Supervisor / Dirección) sí lo decide esta aplicación,
  con el mapeo que Jeremy confirmó el 25-sep-2026 a partir de
  'Directorios de Accesos.xlsx'.

Este módulo empieza con ese mapeo sembrado como una lista estática en código
(ya que hoy no hay permiso de escritura sobre la lista de SharePoint
"Dashboard - Accesos" — ver nota en el plan). Está diseñado para que, el día
que se decida mover esto a un almacén editable (la lista de SharePoint, una
tabla propia, lo que sea), solo haya que reemplazar la función
`_load_seed_accesses()` por una que lea de ahí — el resto del módulo
(get_profile, is_direccion, salvaguarda del último Dirección) no cambia.
"""
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional


class Perfil(str, Enum):
    SUPERVISOR = "Supervisor"
    DIRECCION = "Dirección"
    # Agente (28-oct-2026): personal operativo que registra su guardia de fin de semana (/guardia). No está en este directorio
    # de accesos: se reconoce por el correo de la hoja Agentes (ver app/guardias/agentes.py) y no ve nada del dashboard.
    AGENTE = "Agente"


@dataclass(frozen=True)
class Acceso:
    correo: str
    nombre: str
    empresa: str
    perfil: Perfil


# Excepción documentada (ver plan-automatizacion-login.md, sección "Decisiones
# de Jeremy sobre el control de accesos"): Jeremy es el administrador
# principal — su acceso está garantizado a nivel aplicación, no solo por
# aparecer en esta lista. Si por cualquier motivo llegara a faltar de la
# lista de abajo, esta constante lo sigue dejando entrar como Dirección.
JEREMY_EMAIL = "jeremy.resendiz@grupocsi.com"


def _load_seed_accesses() -> List[Acceso]:
    """
    Lista inicial de personas, tomada de 'Directorios de Accesos.xlsx'
    (25-sep-2026), con el Perfil que Jeremy asignó a cada una ese mismo día.
    """
    return [
        Acceso("ramses.sanchez@grupocsi.com", "Rangel Sanchez Ramses", "INOVITZ", Perfil.DIRECCION),
        Acceso("rodrigo.contreras@grupocsi.com", "Contreras Bazan Rodrigo Israel", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("daniel.rivera@grupocsi.com", "Rivera Molina Daniel", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("elizabeth.martinez@inovitz.com", "Martinez Castellanos Elizabeth", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("kenia.garcia@grupocsi.com", "Garcia Sicardo Kenia Nirvana", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("mariana.ramirez@grupocsi.com", "Ramirez Ruiz Mariana", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("janet.lara@grupocsi.com", "Lara Cora Janet", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("david.german@grupocsi.com", "German Camarillo David", "INOVITZ", Perfil.SUPERVISOR),
        Acceso("luis.ubando@grupocsi.com", "Ubando Rivas Luis", "INOVITZ", Perfil.SUPERVISOR),
        Acceso(JEREMY_EMAIL, "Resendiz Nava Jeremy Michael", "INOVITZ", Perfil.DIRECCION),
        Acceso("luis.luna@grupocsi.com", "Luna Avila Luis", "BUZZWORD", Perfil.DIRECCION),
        Acceso("arturo.jimenez@grupocsi.com", "Jimenez Terron Mario Arturo", "BUZZWORD", Perfil.DIRECCION),
        Acceso("alan.jimenez@grupocsi.com", "Jimenez Torres Alan Dario", "INOVITZ", Perfil.DIRECCION),                    # 2-dic-2026, pedido de Jeremy: mismo perfil que Ramsés y Jeremy
    ]


def _perfil_del_personal(correo: str) -> Optional[Perfil]:
    """Parche 18.13: quien Dirección da de alta con correo en Equipo (Team Leader o Supervisor de una campaña) o en Liderazgo y administración (administrativos y
    líderes sin campaña) entra con perfil Supervisor, sin tocar esta lista. Solo personal vigente: con la baja pierde la entrada. Dirección sigue saliendo
    únicamente de la lista fija de arriba. Si algo falla (sin base de datos, sin personal) devuelve None: nunca abre la puerta por error."""
    mail = (correo or "").strip().lower()
    if not mail or "@" not in mail:
        return None
    try:
        from app.campanas import store
        if not store.activo():
            return None
        for p in store.lideres():
            if str(p.get("mail") or "").strip().lower() == mail and not p.get("baja"):
                return Perfil.SUPERVISOR
    except Exception:                                                              # noqa: BLE001
        return None
    return None


class AccessDirectory:
    """Directorio de accesos en memoria, indexado por correo (case-insensitive)."""

    def __init__(self, accesses: Optional[List[Acceso]] = None):
        accesses = accesses if accesses is not None else _load_seed_accesses()
        self._by_email: Dict[str, Acceso] = {a.correo.lower(): a for a in accesses}
        self._validate_safeguard()

    def _validate_safeguard(self) -> None:
        """
        Salvaguarda del proyecto (ver plan-automatizacion-login.md): nunca debe
        quedar el dashboard sin al menos un perfil Dirección. Esto se valida
        al cargar el directorio — si algún día este directorio se vuelve
        editable en vivo, la misma validación debe correr antes de aceptar
        cualquier cambio que quite el último Dirección.
        """
        if not any(a.perfil == Perfil.DIRECCION for a in self._by_email.values()):
            raise RuntimeError(
                "Configuración de accesos inválida: no queda ningún usuario con "
                "perfil Dirección. El dashboard se quedaría sin nadie que pueda "
                "administrar accesos — corrige la lista antes de desplegar."
            )

    def get_profile(self, correo: str) -> Optional[Perfil]:
        """
        Perfil de un correo ya autenticado por Entra ID. None si el correo no
        está en el directorio — en teoría no debería pasar (Entra ID ya
        filtró por el grupo de seguridad antes de llegar aquí), pero se
        maneja explícitamente en vez de asumir, por honestidad: si pasa, es
        una desincronización entre el grupo de Entra ID y este directorio que
        hay que resolver, no algo que la app deba adivinar.
        """
        if correo.lower() == JEREMY_EMAIL:
            return Perfil.DIRECCION  # Excepción de entrada garantizada, ver docstring del módulo.
        acceso = self._by_email.get(correo.lower())
        if acceso:
            return acceso.perfil
        return _perfil_del_personal(correo)

    def is_direccion(self, correo: str) -> bool:
        return self.get_profile(correo) == Perfil.DIRECCION

    def all_accesses(self) -> List[Acceso]:
        return list(self._by_email.values())


# Instancia única usada por el resto de la aplicación.
directory = AccessDirectory()
