"""Lo que destapó la tercera revisión de código.

Dos son de otra categoría: que la base nunca se suba al repo y que no haya
contraseñas escritas en el código.
"""
import os
import subprocess
import sys
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import caja
from app import crear_app
from caja import ErrorCaja
from config import Config
from models import (CITA_ATENDIDA, ROL_BARBERO, ROL_DUENO, Cita, CitaServicio,
                    Cliente, Horario, Servicio, Usuario, ahora_local, db)

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ConfigTest(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True


@pytest.fixture
def app():
    app = crear_app(ConfigTest)
    with app.app_context():
        db.drop_all()
        db.create_all()
        for nombre, login, rol in [("Ramiro", "ramiro", ROL_DUENO),
                                   ("Chava", "chava", ROL_BARBERO)]:
            u = Usuario(nombre=nombre, usuario=login, rol=rol)
            u.set_password("secreto123")
            db.session.add(u)
        db.session.add(Servicio(nombre="Corte", duracion_min=60,
                                precio_centavos=25050, orden=1))
        for d in range(7):
            db.session.add(Horario(dia=d, abre="10:00", cierra="20:00"))
        db.session.commit()
        yield app
        db.session.remove()


def entrar(app, quien="ramiro"):
    c = app.test_client()
    c.post("/entrar", data={"usuario": quien, "password": "secreto123"})
    return c


# --- Lo que NUNCA puede volver al repo ---------------------------------------

def test_la_base_de_datos_no_esta_en_el_repo():
    """El .gitignore cubría `data/*.db` pero no el `-wal`, que pesa megas y
    SQLite reproduce al abrir: ninguno de los dos va al repo."""
    rastreados = subprocess.run(["git", "ls-files"], cwd=RAIZ,
                                capture_output=True, text=True).stdout.split()
    prohibidos = [f for f in rastreados
                  if f.endswith((".db", ".db-wal", ".db-shm", ".db-journal"))
                  or f == ".coverage" or f.startswith("data/respaldos/")]
    assert not prohibidos, f"datos del negocio en el repo: {prohibidos}"


def test_el_gitignore_cubre_los_laterales_de_sqlite():
    """Ignorar sólo el .db deja fuera los archivos donde SQLite guarda lo
    que todavía no ha volcado."""
    ignore = open(os.path.join(RAIZ, ".gitignore")).read()
    for patron in ("data/*.db", "data/*.db-wal", "data/*.db-shm",
                   "data/respaldos/", ".coverage"):
        assert patron in ignore, f"falta «{patron}» en .gitignore"


def test_el_seed_no_trae_una_contrasena_escrita_en_el_codigo():
    """Una contraseña fija en el código termina usándose de verdad."""
    seed = open(os.path.join(RAIZ, "seed.py")).read()
    assert 'DEMO_PASSWORD", "' not in seed, "hay una contraseña por defecto fija"
    assert "clave_dictable()" in seed, "debería generar una si no se da"


# --- Cobrar sin esperar al reloj ---------------------------------------------

def _cita(app, inicio, dura=timedelta(hours=1)):
    with app.app_context():
        cli = Cliente(nombre=f"Cliente {inicio:%H%M}", telefono="33")
        db.session.add(cli)
        db.session.flush()
        c = Cita(cliente_id=cli.id, barbero_id=1, inicio=inicio,
                 fin=inicio + dura, total_centavos=25050)
        db.session.add(c)
        db.session.flush()
        db.session.add(CitaServicio(cita_id=c.id, servicio_id=1,
                                    precio_centavos=25050, duracion_min=60))
        db.session.commit()
        return c.id


def test_se_puede_cobrar_una_cita_empezada_antes_de_que_termine(app):
    """Un corte de 10:00 a 11:00 que se acabó a las 10:40 no se podía cobrar
    hasta las 11:00: el único enlace vivía en el bloque de pendientes, que
    exige `fin <= ahora`. El barbero acababa duplicando la venta en mostrador."""
    ini = ahora_local() - timedelta(minutes=40)      # empezó, no ha terminado
    cid = _cita(app, ini)
    h = entrar(app).get(f"/panel/agenda/?dia={ini.date().isoformat()}") \
        .get_data(as_text=True)
    assert f"/panel/agenda/{cid}/cobrar" in h, "no hay forma de cobrarla"


def test_no_se_ofrece_cobrar_una_cita_que_no_ha_empezado(app):
    """Ofrecerlo en una cita de la semana que viene hacía que un toque mal dado
    la marcara cobrada con la fecha de HOY: entraba al corte de hoy,
    desaparecía de la agenda, y `cancelar` ya se negaba a deshacerlo."""
    ini = ahora_local() + timedelta(days=3)
    cid = _cita(app, ini)
    h = entrar(app).get(f"/panel/agenda/?dia={ini.date().isoformat()}") \
        .get_data(as_text=True)
    assert f"/panel/agenda/{cid}/cobrar" not in h


def test_el_monto_sugerido_no_tira_los_centavos(app):
    """En una app cuya regla es que el corte cuadre con la caja, el cobro de
    un toque no puede sub-registrar 50 centavos."""
    with app.app_context():
        cli = Cliente(nombre="Ana", telefono="34")
        db.session.add(cli)
        db.session.flush()
        ini = ahora_local() + timedelta(hours=1)
        c = Cita(cliente_id=cli.id, barbero_id=1, inicio=ini,
                 fin=ini + timedelta(hours=1), total_centavos=25050)
        db.session.add(c)
        db.session.commit()
        cid = c.id
    h = entrar(app).get(f"/panel/agenda/{cid}/cobrar").get_data(as_text=True)
    assert 'value="250.50"' in h, "el precio sugerido perdió los centavos"


# --- Guardas que faltaban ----------------------------------------------------

def test_cancelar_una_cobrada_vieja_sin_monto_no_revienta(app):
    """Una cita marcada atendida ANTES de que existieran las columnas de cobro
    las tiene en NULL, y dividir None entre 100 daba un 500 justo al intentar
    protegerla."""
    with app.app_context():
        cli = Cliente(nombre="Vieja", telefono="35")
        db.session.add(cli)
        db.session.flush()
        ini = ahora_local() - timedelta(days=30)
        c = Cita(cliente_id=cli.id, barbero_id=1, inicio=ini,
                 fin=ini + timedelta(hours=1), total_centavos=25050,
                 estado=CITA_ATENDIDA)          # sin cobrado_centavos
        db.session.add(c)
        db.session.commit()
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="ya se cobró"):
            caja.cancelar(c, ramiro)


def test_un_barbero_inventado_en_el_mostrador_no_revienta(app):
    """Un id que no existe daba IntegrityError (500); uno válido pero de
    alguien de baja se colaba al reporte de cuánto produjo cada quien."""
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="no existe o está dado de baja"):
            caja.cobro_directo(ramiro, [1], barbero_id=99999)

        chava = Usuario.query.filter_by(usuario="chava").first()
        chava.activo = False
        db.session.commit()
        with pytest.raises(ErrorCaja, match="dado de baja"):
            caja.cobro_directo(ramiro, [1], barbero_id=chava.id)


def test_el_mostrador_no_da_500_con_un_barbero_invalido(app):
    r = entrar(app).post("/panel/agenda/mostrador",
                         data={"servicios": "1", "barbero": "99999",
                               "metodo_pago": "efectivo"},
                         follow_redirects=True)
    assert r.status_code == 200
    assert "no existe o está dado de baja" in r.get_data(as_text=True)


@pytest.mark.parametrize("valor", ["abc", "cualquier-cosa", "1.5", "0x1"])
def test_un_profesional_con_texto_raro_no_da_500(app, valor):
    """La ruta acepta texto libre: `int()` sin guardia reventaba con un 500."""
    c = app.test_client()
    c.post("/reservar/servicio/1")
    r = c.post(f"/reservar/profesional/{valor}", follow_redirects=True)
    assert r.status_code == 200


def test_no_se_puede_reclamar_la_cuenta_de_otro_sabiendo_su_telefono(app):
    """Quien ya tiene cuenta no se puede adoptar con sólo saber su WhatsApp:
    eso entregaba su historial de visitas."""
    with app.app_context():
        duena = Cliente(nombre="Ana", telefono="3311112222",
                        email="ana@example.com")
        duena.registrar_cuenta("suclave123")
        db.session.add(duena)
        db.session.commit()
        antes = duena.password_hash

    from reservas import _resolver_cliente

    class Falso:
        form = {"modo": "cuenta", "nombre": "Intruso",
                "telefono": "3311112222", "email": "intruso@example.com",
                "password": "otraclave"}

    with app.app_context():
        cliente = _resolver_cliente(Falso())
        db.session.commit()
        ana = Cliente.query.filter_by(telefono="3311112222").first()
        assert ana.password_hash == antes, "le cambiaron la contraseña a Ana"
        assert ana.nombre == "Ana"
        assert cliente.id != ana.id, "se quedó con el registro de Ana"


# --- El horario que mataba el día en silencio --------------------------------

def _horario(**extra):
    datos = {}
    for d in range(7):
        datos[f"abre_{d}"] = "10:00"
        datos[f"cierra_{d}"] = "20:00"
    datos.update(extra)
    return datos


@pytest.mark.parametrize("caso,extra,pista", [
    ("sin dos puntos", {"abre_0": "1000"}, "no es una hora válida"),
    ("cierra antes de abrir", {"abre_0": "20:00", "cierra_0": "10:00"}, "Revisa el orden"),
    ("descanso al revés", {"descanso_inicio_0": "16:00", "descanso_fin_0": "14:00"},
     "termina antes de empezar"),
    ("descanso fuera del horario", {"descanso_inicio_0": "22:00", "descanso_fin_0": "23:00"},
     "queda fuera del horario"),
    ("descanso a medias", {"descanso_inicio_0": "14:00"}, "inicio y de fin"),
    ("descanso sin dos puntos", {"descanso_inicio_0": "1400",
                                 "descanso_fin_0": "1600"}, "no es una hora válida"),
])
def test_un_horario_imposible_se_rechaza_con_su_razon(app, caso, extra, pista):
    """Antes se guardaba tan contento, Ramiro veía «Horario guardado» en verde,
    y ese día dejaba de ofrecer horas para siempre sin un error en ningún lado."""
    r = entrar(app).post("/panel/negocio/horario", data=_horario(**extra),
                         follow_redirects=True)
    texto = r.get_data(as_text=True)
    assert pista in texto, f"«{caso}» no se rechazó"
    with app.app_context():
        h = Horario.query.filter_by(dia=0).first()
        # Nada de lo rechazado puede acabar en la base — ni por el eco del
        # formulario, que al hacerse sobre las filas del ORM las guardaba solas.
        assert h.abre == "10:00" and h.descanso_inicio in (None, ""), \
            f"«{caso}» se guardó igual: {h.abre} {h.descanso_inicio}"


def test_un_horario_valido_si_se_guarda(app):
    entrar(app).post("/panel/negocio/horario",
                     data=_horario(abre_0="09:00", descanso_inicio_0="14:00",
                                   descanso_fin_0="16:00"))
    with app.app_context():
        h = Horario.query.filter_by(dia=0).first()
        assert h.abre == "09:00" and h.descanso_inicio == "14:00"
        assert h.tramos_en_minutos == [(540, 840), (960, 1200)]


# --- Coherencia -------------------------------------------------------------

def test_el_login_no_tiene_las_iniciales_a_mano():
    """La app se entrega en blanco a otra barbería: el login no puede decir FP."""
    login = open(os.path.join(RAIZ, "templates", "login.html")).read()
    assert ">FP<" not in login
    assert "ajustes.iniciales" in login


def test_las_dependencias_estan_fijadas():
    """Sin versión, rehacer el venv en el servidor se trae lo que haya salido
    y un salto mayor de Flask rompe el despliegue sin tocar una línea."""
    req = open(os.path.join(RAIZ, "requirements.txt")).read().strip().splitlines()
    sin_fijar = [r for r in req if r.strip() and not r.startswith("#")
                 and not any(op in r for op in ("==", ">=", "~="))]
    assert not sin_fijar, f"dependencias sin versión: {sin_fijar}"


def test_el_eco_del_formulario_no_ensucia_la_base(app):
    """Al devolver lo tecleado tras un error se rellenaban las filas del ORM,
    que quedaban sucias y SQLAlchemy guardaba solas en la siguiente consulta:
    el horario recién rechazado terminaba escrito igual."""
    ramiro = entrar(app)
    ramiro.post("/panel/negocio/horario", data=_horario(abre_0="1000"),
                follow_redirects=True)
    # Una consulta cualquiera dispara el autoflush; si algo quedó sucio, se
    # habría escrito para cuando se mire.
    ramiro.get("/panel/negocio/horario")
    with app.app_context():
        assert Horario.query.filter_by(dia=0).first().abre == "10:00"


def test_el_formulario_rechazado_conserva_los_dias_buenos(app):
    """Por un dedazo en un día no se puede obligar a reteclear la semana."""
    h = entrar(app).post("/panel/negocio/horario",
                         data=_horario(abre_0="1000", cierra_3="21:00"),
                         follow_redirects=True).get_data(as_text=True)
    assert 'value="21:00"' in h, "perdió los cambios buenos de otros días"


def test_lo_mal_escrito_se_le_dice_al_usuario_aunque_el_campo_quede_vacio(app):
    """`type="time"` DESCARTA lo que no sea HH:MM: devolver "1000" en el HTML
    deja la casilla EN BLANCO por mucho que el value esté ahí. La prueba
    anterior miraba el HTML, pasaba en verde, y el usuario veía un hueco.
    Comprobado con un navegador de verdad."""
    h = entrar(app).post("/panel/negocio/horario",
                         data=_horario(abre_0="1000"),
                         follow_redirects=True).get_data(as_text=True)
    assert "escribiste «1000»" in h, "no le dice qué había escrito"
    assert "no es una hora válida" in h


# --- El respaldo: que no destruya nada cuando el archivo no sirve ------------

def test_restaurar_un_archivo_que_no_es_base_no_toca_la_actual(tmp_path):
    """Antes copiaba primero y verificaba después: con un archivo malo la base
    viva ya estaba pisada, los laterales borrados, y salía una traza."""
    import shutil
    import sqlite3
    import subprocess

    trabajo = tmp_path / "app"
    shutil.copytree(RAIZ, trabajo, symlinks=True,
                    ignore=shutil.ignore_patterns(".venv", ".git", "__pycache__",
                                                  ".pytest_cache", "data"))
    (trabajo / "data").mkdir()
    base = trabajo / "data" / "barberia.db"
    con = sqlite3.connect(base)
    con.executescript("create table usuarios(id integer primary key);"
                      "create table productos(id integer primary key);"
                      "create table movimientos(id integer primary key);"
                      "insert into usuarios values (1);")
    con.commit()
    con.close()
    antes = base.read_bytes()

    basura = trabajo / "no-es-una-base.db"
    basura.write_text("esto no es sqlite")

    r = subprocess.run([sys.executable, "deploy/respaldo.py", "restaurar",
                        str(basura)], cwd=trabajo, capture_output=True, text=True)
    assert "no sirve como respaldo" in r.stdout
    assert "No se tocó la base actual" in r.stdout
    assert "Traceback" not in r.stderr
    assert base.read_bytes() == antes, "la base viva quedó pisada"


def test_las_copias_de_rescate_del_respaldo_estan_ignoradas():
    """Dejarlas en data/ con nombres tipo `barberia.db.antes-de-...` las sacaba
    de todos los patrones del .gitignore, y el siguiente `git add -A` habría
    vuelto a meter la base entera al repo — la fuga recién purgada."""
    import subprocess
    for nombre in ("data/respaldos/antes-de-restaurar-20990101-0000-barberia.db",
                   "data/respaldos/antes-de-restaurar-20990101-0000-barberia.db-wal",
                   "data/respaldos/antes-de-restaurar-20990101-0000-barberia.db-shm"):
        r = subprocess.run(["git", "check-ignore", nombre], cwd=RAIZ,
                           capture_output=True, text=True)
        assert r.returncode == 0, f"«{nombre}» NO está ignorado"


def test_el_seed_no_inventa_contrasenas_para_cuentas_que_ya_existen():
    """Al reejecutarlo sobre una base viva imprimía una clave recién generada
    para `ramiro` y `admin` que no abría nada, sin forma de distinguirla."""
    seed = open(os.path.join(RAIZ, "seed.py")).read()
    assert "nuevos" in seed and "CREADAS AHORA" in seed
    assert "NO se les tocó la contraseña" in seed


def test_sqlalchemy_esta_fijado_explicitamente():
    """Flask-SQLAlchemy sólo pide ">=2.0.16": sin esta línea el servidor se
    traía la que hubiera salido, incluido un salto mayor."""
    req = open(os.path.join(RAIZ, "requirements.txt")).read()
    assert "SQLAlchemy==" in req


def test_las_dependencias_de_prueba_no_van_al_servidor():
    """El README instala requirements.txt en el servidor; playwright pesa
    cientos de megas y no pinta nada ahí."""
    req = open(os.path.join(RAIZ, "requirements.txt")).read().lower()
    for solo_desarrollo in ("playwright", "pytest", "coverage", "pyflakes"):
        assert solo_desarrollo not in req, f"{solo_desarrollo} está en el despliegue"
    assert os.path.exists(os.path.join(RAIZ, "requirements-dev.txt"))


# --- Lo que destapó la quinta revisión ---------------------------------------

def test_la_guarda_del_servicio_falla_cerrado(monkeypatch):
    """systemd devuelve cadena vacía cuando la unidad no declara
    WorkingDirectory, y `Path("")` resuelve al directorio actual: la
    comparación daba False y la guarda dejaba pasar CON EL SERVICIO VIVO —
    justo la pérdida de datos que existe para evitar."""
    import subprocess as sp

    sys.path.insert(0, os.path.join(RAIZ, "deploy"))
    import respaldo

    class Resp:
        def __init__(self, out):
            self.stdout = out

    def falso(cmd, **kw):
        if "is-active" in cmd:
            return Resp("active\n")
        return Resp("\n")            # sin WorkingDirectory

    monkeypatch.setattr(sp, "run", falso)
    monkeypatch.setattr(respaldo.subprocess, "run", falso)
    assert respaldo._servicio_corriendo() is True, "la guarda dejó pasar"


def test_la_guarda_deja_pasar_solo_si_el_servicio_es_de_otra_carpeta(monkeypatch):
    sys.path.insert(0, os.path.join(RAIZ, "deploy"))
    import respaldo

    class Resp:
        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(respaldo.subprocess, "run",
                        lambda cmd, **kw: Resp("active\n") if "is-active" in cmd
                        else Resp("/otra/carpeta\n"))
    assert respaldo._servicio_corriendo() is False


def test_las_copias_de_rescate_llevan_segundos():
    """Restaurar, ver que era el archivo equivocado y restaurar otra vez en el
    mismo minuto pisaba la única copia de la base viva."""
    sys.path.insert(0, os.path.join(RAIZ, "deploy"))
    import respaldo
    assert len(respaldo.sello_fino()) > len(respaldo.sello())
    assert respaldo.sello_fino()[:13] == respaldo.sello()[:13]


def test_las_copias_de_rescate_se_podan():
    """Cada restauración deja una base completa y el servidor es chico."""
    fuente = open(os.path.join(RAIZ, "deploy", "respaldo.py")).read()
    assert "antes-de-restaurar-*-barberia.db" in fuente


def test_no_se_cobra_una_cita_que_no_ha_empezado_ni_por_url(app):
    """La regla vivía sólo en la plantilla, y a esa pantalla se llega por URL:
    un marcador, el historial del navegador. Cobrar la del martes la sellaba
    con la fecha de hoy, entraba al corte de hoy y `cancelar` ya se negaba."""
    import caja
    from caja import ErrorCaja

    ini = ahora_local() + timedelta(days=3)
    cid = _cita(app, ini)
    with app.app_context():
        ramiro = Usuario.query.filter_by(usuario="ramiro").first()
        with pytest.raises(ErrorCaja, match="todavía no empieza"):
            caja.cobrar(db.session.get(Cita, cid), ramiro)

    r = entrar(app).post(f"/panel/agenda/{cid}/cobrar",
                         data={"cobrado": "250"}, follow_redirects=True)
    assert "todavía no empieza" in r.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(Cita, cid).cobrado_centavos is None
