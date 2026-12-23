"""Configuración común de las pruebas."""
import logging


def pytest_configure(config):
    # Werkzeug imprime cada petición. En las pruebas con navegador son cientos
    # y ahogan el mensaje del fallo, que es lo único que se necesita leer.
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
