"""Añade columnas nuevas a una base que ya existe.

`create_all()` crea tablas que faltan pero NUNCA altera una que ya está: si
agrego un campo, en mi máquina funciona (base nueva) y en la de Ramiro revienta
con "no such column". Como su base ya va a tener datos reales, borrarla y
rehacerla no es opción.

Alembic sería lo correcto en un proyecto grande; para este tamaño, comparar el
modelo contra la tabla y hacer los ALTER que falten es suficiente y no añade
dependencias. Sólo AGREGA: nunca borra ni cambia una columna, porque eso sí
puede perder datos y debe hacerse a mano y a conciencia.
"""
from sqlalchemy import inspect, text


def aplicar(app, db):
    """Devuelve la lista de columnas agregadas, para poder registrarlo."""
    agregadas = []
    with app.app_context():
        inspector = inspect(db.engine)
        tablas_reales = set(inspector.get_table_names())

        for tabla in db.metadata.sorted_tables:
            if tabla.name not in tablas_reales:
                continue        # de esa se encarga create_all()

            existentes = {c["name"] for c in inspector.get_columns(tabla.name)}
            for col in tabla.columns:
                if col.name in existentes:
                    continue

                tipo = col.type.compile(db.engine.dialect)
                sql = f'ALTER TABLE "{tabla.name}" ADD COLUMN "{col.name}" {tipo}'

                # SQLite exige un default constante para añadir una columna NOT
                # NULL a una tabla con filas. Si no lo hay, se agrega nullable:
                # es preferible a que el arranque falle.
                if not col.nullable and col.default is not None:
                    valor = col.default.arg
                    if not callable(valor):
                        literal = f"'{valor}'" if isinstance(valor, str) else int(valor) \
                            if isinstance(valor, bool) else valor
                        sql += f" NOT NULL DEFAULT {literal}"

                with db.engine.begin() as conn:
                    conn.execute(text(sql))
                agregadas.append(f"{tabla.name}.{col.name}")

    # --- ÍNDICES ---
    # `create_all()` tampoco los crea sobre una tabla que ya existe: el índice
    # único que impide dos citas en el mismo hueco no aparecía en la base de
    # Ramiro, sólo en una recién hecha. Mismo agujero que con las columnas.
    with app.app_context():
        inspector = inspect(db.engine)
        tablas_reales = set(inspector.get_table_names())
        for tabla in db.metadata.sorted_tables:
            if tabla.name not in tablas_reales:
                continue
            existentes = {i["name"] for i in inspector.get_indexes(tabla.name)}
            for indice in tabla.indexes:
                if indice.name in existentes:
                    continue
                try:
                    indice.create(bind=db.engine)
                    agregadas.append(f"índice {indice.name}")
                except Exception as e:
                    # Un índice único que no se puede crear porque los datos ya
                    # lo violan NO puede tumbar el arranque: se avisa y sigue.
                    print(f"AVISO: no se pudo crear el índice {indice.name}: {e}")

    return agregadas
