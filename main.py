"""Orquestrador principal da automação de relatório do ERP e envio via WhatsApp Web."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from src.config import ProjectPaths, build_project_paths, load_erp_credentials, load_settings
from src.erp_downloader import ErpDownloadError, ReportArtifact, download_erp_reports
from src.logger import setup_logger
from src.pdf_summarizer import build_executive_summary
from src.updater import check_and_update
from src.whatsapp_web_sender import (
    WhatsAppSendError,
    pair_whatsapp_session,
    send_alert_to_whatsapp_group,
    send_reports_to_whatsapp_group,
)


def parse_args() -> argparse.Namespace:
    """Define e interpreta os argumentos de linha de comando."""
    parser = argparse.ArgumentParser(
        description="Automação portátil: gera relatório PDF no ERP e envia em grupo do WhatsApp Web."
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Executa os navegadores em modo oculto (sem janela visível).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Baixa o PDF, seleciona o grupo e anexa o arquivo no WhatsApp, mas para antes de enviar.",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Executa apenas o login, geração, download e validação do PDF no ERP.",
    )
    parser.add_argument(
        "--wpp-login",
        action="store_true",
        help="Abre o WhatsApp Web em modo visível para parear via QR Code e validar o grupo.",
    )
    parser.add_argument(
        "--record-erp",
        action="store_true",
        help="Abre o Playwright Codegen na URL do ERP para gravar seus cliques e descobrir seletores.",
    )
    parser.add_argument(
        "--gui",
        action="store_true",
        help="Abre a interface gráfica para configurar, gravar seletores e executar o fluxo.",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Verifica e aplica atualizações do GitHub preservando configurações e sessões locais.",
    )
    return parser.parse_args()


def run_erp_recorder(paths: ProjectPaths, erp_url: str, logger_name: str = "disparo_faturamento") -> int:
    """Inicia o Playwright Codegen para observar o usuário navegando no ERP e gerar seletores."""
    import logging

    logger = logging.getLogger(logger_name)
    output_script = paths.logs_dir / "erp_gravado.py"
    logger.info("Iniciando Playwright Codegen para gravar o fluxo do ERP...")
    logger.info("URL inicial: %s", erp_url)
    logger.info("O código gravado será salvo em: %s", output_script)

    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(paths.browsers_dir)

    cmd = [
        sys.executable,
        "-m",
        "playwright",
        "codegen",
        erp_url,
        "--target",
        "python",
        "-o",
        str(output_script),
    ]
    result = subprocess.run(cmd, env=env, check=False)
    logger.info("Gravação encerrada (código %d). Revise %s para copiar os seletores.", result.returncode, output_script)
    return result.returncode


def main() -> int:
    """Ponto de entrada principal da automação."""
    base_dir = Path(__file__).resolve().parent
    paths = build_project_paths(base_dir=base_dir)
    logger = setup_logger(paths.log_file)
    args = parse_args()

    if args.gui:
        from src.gui import launch_gui

        return launch_gui(base_dir=base_dir)

    try:
        settings = load_settings(paths)
    except (FileNotFoundError, ValueError) as exc:
        logger.error("Erro de configuração: %s", exc)
        return 1

    # Atualização manual via --update
    if args.update:
        try:
            check_and_update(paths=paths, settings=settings, logger=logger, force=False)
            return 0
        except Exception as exc:  # noqa: BLE001
            logger.error("Erro ao atualizar pelo GitHub: %s", exc)
            return 1

    # Modo de gravação assistida (Playwright Codegen) para aprender os seletores do ERP
    if args.record_erp:
        erp_url = str(settings.get("erp", {}).get("url", "")).strip()
        if not erp_url:
            logger.error("Defina 'erp.url' em config/settings.yaml antes de usar --record-erp.")
            return 1
        return run_erp_recorder(paths, erp_url)

    # Modo de pareamento inicial do WhatsApp Web (sempre visível)
    if args.wpp_login:
        try:
            pair_whatsapp_session(paths=paths, settings=settings, logger=logger)
            return 0
        except WhatsAppSendError as exc:
            logger.error("Erro no pareamento do WhatsApp Web: %s", exc)
            return 1

    # Auto-atualização silenciosa antes do disparo (quando configurada)
    updater_cfg = settings.get("updater", {})
    if bool(updater_cfg.get("auto_update", True)):
        try:
            check_and_update(paths=paths, settings=settings, logger=logger, force=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Não foi possível checar atualizações (continuando com versão local): %s", exc)

    # Fluxo principal: ERP -> WhatsApp Web
    try:
        credentials = load_erp_credentials(paths)
    except ValueError as exc:
        logger.error("Erro nas credenciais: %s", exc)
        return 1

    recovery_cfg = settings.get("erp", {}).get("recovery", {})
    max_attempts = 1 if args.dry_run else max(1, int(recovery_cfg.get("max_attempts", 4)))
    retry_interval_s = max(0, int(recovery_cfg.get("retry_interval_seconds", 900)))
    notify_failure = bool(recovery_cfg.get("notify_on_final_failure", True))

    artifacts: list[ReportArtifact] = []
    last_erp_error: ErpDownloadError | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            artifacts = download_erp_reports(
                paths=paths,
                settings=settings,
                credentials=credentials,
                logger=logger,
                headless=args.headless,
            )
            last_erp_error = None
            break
        except ErpDownloadError as exc:
            last_erp_error = exc
            logger.error("Falha na etapa do ERP (tentativa %d/%d): %s", attempt, max_attempts, exc)
            if attempt < max_attempts and retry_interval_s > 0:
                logger.info(
                    "Auto-recuperação: aguardando %d segundos antes da próxima tentativa...",
                    retry_interval_s,
                )
                time.sleep(retry_interval_s)

    if last_erp_error is not None:
        if notify_failure and not args.report_only and not args.dry_run:
            alert_msg = (
                f"⚠️ *Alerta DisparoFaturamento:* Não foi possível gerar os relatórios no ERP "
                f"após {max_attempts} tentativa(s).\nMotivo: {last_erp_error}"
            )
            send_alert_to_whatsapp_group(
                paths=paths,
                settings=settings,
                alert_message=alert_msg,
                logger=logger,
                headless=args.headless,
            )
        return 1

    if args.report_only:
        for item in artifacts:
            logger.info("Modo --report-only concluído (%s): %s", item.label, item.pdf_path)
        return 0

    summary_message = build_executive_summary(artifacts=artifacts, settings=settings, logger=logger)
    if summary_message:
        logger.info("Resumo executivo extraído com sucesso dos PDFs.")
    else:
        logger.warning("Resumo executivo não gerado (desativado ou layout do PDF não reconhecido).")

    try:
        send_reports_to_whatsapp_group(
            paths=paths,
            settings=settings,
            artifacts=artifacts,
            logger=logger,
            headless=args.headless,
            dry_run=args.dry_run,
            summary_message=summary_message,
        )
    except WhatsAppSendError as exc:
        logger.error("Falha na etapa do WhatsApp Web: %s", exc)
        return 1

    if not args.dry_run:
        for item in artifacts:
            try:
                if item.pdf_path.exists():
                    item.pdf_path.unlink()
                    logger.info("PDF removido da pasta downloads após envio: %s", item.pdf_path.name)
            except OSError as exc:
                logger.warning("Não foi possível remover o PDF '%s': %s", item.pdf_path.name, exc)

    logger.info("Fluxo completo finalizado com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
