import json
import logging
import os
import azure.functions as func
from main import main as run_pipeline
from src.utils.helpers import load_config
from src.pipelines import Comunes, Moras, Inactivos, Creditos

logging.getLogger("azure").setLevel(logging.WARNING)
logging.captureWarnings(True)

app = func.FunctionApp()

@app.timer_trigger(schedule="0 0 11 * * *", arg_name="timer", use_monitor=False)
def alivio_diario(timer: func.TimerRequest) -> None:
    """Corre el proceso completo todos los días a las 6:00 a. m. de Bogotá (11:00 UTC)."""
    fecha = os.environ.get("FECHA_PROCESO_FORZADA") or None
    if fecha:
        logging.warning("FECHA_PROCESO_FORZADA=%s: se procesa esa fecha en vez de hoy. Quitarla después de probar.", fecha)
    if timer.past_due:
        logging.warning("alivio_diario arrancó tarde (past_due)")
    run_pipeline(fecha)
    
@app.route(route="probar_moras", auth_level=func.AuthLevel.FUNCTION)
def probar_moras(req: func.HttpRequest) -> func.HttpResponse:
    """Corre comunes + exclusiones + Moras para ?fecha=YYYY-MM-DD. Solo para pruebas."""
    
    fecha = req.params.get("fecha")
    if not fecha:
        return func.HttpResponse("Falta el parámetro ?fecha=YYYY-MM-DD", status_code=400)
    
    cfg = load_config()
    comunes = Comunes.run_comunes(cfg=cfg, fecha=fecha)
    oferta = Moras.run_moras(cfg=cfg, common_files=comunes, fecha=fecha)
    
    return func.HttpResponse(
        json.dumps({"fecha":fecha, "oferta_moras": len(oferta["Moras"])}),
        mimetype="application/json",
        status_code=200
    )    

@app.route(route="probar_inactivos", auth_level=func.AuthLevel.FUNCTION)
def probar_inactivos(req: func.HttpRequest) -> func.HttpResponse:
    """Corre comunes + exclusiones + Inactivos para ?fecha=YYYY-MM-DD. Solo para pruebas."""
    
    fecha = req.params.get("fecha")
    if not fecha:
        return func.HttpResponse("Falta el parámetro ?fecha=YYYY-MM-DD", status_code=400)
    
    cfg = load_config()
    comunes = Comunes.run_comunes(cfg=cfg, fecha=fecha)
    oferta = Inactivos.run_inactivos(cfg=cfg, common_files=comunes, fecha=fecha)
    
    return func.HttpResponse(
        json.dumps({"fecha":fecha, "oferta":len(oferta["Inactivos"])}),
        mimetype="application/json",
        status_code=200,
    )
    
@app.route(route="probar_creditos", auth_level=func.AuthLevel.FUNCTION)
def probar_creditos(req: func.HttpRequest) -> func.HttpResponse:
    """Corre comunes + exclusiones + Creditos para ?fecha=YYYY-MM-DD. Solo para pruebas."""
    
    fecha = req.params.get("fecha")
    if not fecha:
        return func.HttpResponse("Falta el parámetro ?fecha=YYYY-MM-DD", status_code=400)
    
    cfg = load_config()
    comunes = Comunes.run_comunes(cfg=cfg, fecha=fecha)
    oferta = Creditos.run_creditos(cfg=cfg, common_files=comunes, fecha=fecha)

    return func.HttpResponse(
        json.dumps({"fecha":fecha, "oferta":len(oferta["Creditos"])}),
        mimetype="application/json",
        status_code=200,
    )