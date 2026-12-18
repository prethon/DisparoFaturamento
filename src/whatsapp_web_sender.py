"""Módulo de envio de PDFs para grupos e/ou números via WhatsApp Web com sessão persistente."""

from __future__ import annotations

import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from src.config import ProjectPaths
from src.erp_downloader import ReportArtifact


class WhatsAppSendError(RuntimeError):
    """Erro específico durante a autenticação ou envio pelo WhatsApp Web."""


def _visible_locator(page: Page, selector: str):
    """Retorna o primeiro elemento visível dentre uma lista de seletores separados por vírgula."""
    parts = [f"{part.strip()}:visible" for part in selector.split(",") if part.strip()]
    return page.locator(", ".join(parts)).first


def _save_wpp_screenshot(page: Page | None, logs_dir: Path, logger: logging.Logger) -> None:
    """Captura screenshot de diagnóstico em logs/ caso ocorra falha no WhatsApp Web."""
    if page is None:
        return
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        screenshot_path = logs_dir / f"erro_wpp_{timestamp}.png"
        page.screenshot(path=str(screenshot_path), full_page=True)
        logger.error("Screenshot de erro do WhatsApp Web salvo em: %s", screenshot_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Não foi possível salvar screenshot de erro do WhatsApp Web: %s", exc)


def _open_persistent_context(
    playwright: Any,
    session_dir: Path,
    headless: bool,
    nav_timeout: int,
) -> BrowserContext:
    """Abre contexto persistente do Chromium mantendo a sessão do WhatsApp Web."""
    if sys.platform == "darwin":
        platform_token = "Macintosh; Intel Mac OS X 10_15_7"
    elif sys.platform.startswith("win"):
        platform_token = "Windows NT 10.0; Win64; x64"
    else:
        platform_token = "X11; Linux x86_64"

    desktop_ua = (
        f"Mozilla/5.0 ({platform_token}) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=str(session_dir),
        channel="chromium",
        headless=headless,
        accept_downloads=False,
        viewport={"width": 1366, "height": 900},
        user_agent=desktop_ua,
    )
    context.set_default_navigation_timeout(nav_timeout)
    return context


def _wait_for_wpp_authenticated(
    page: Page,
    chat_list_selector: str,
    login_qr_timeout_ms: int,
    headless: bool,
    logger: logging.Logger,
) -> None:
    """Garante que o WhatsApp Web está autenticado; se necessário em modo visível, aguarda QR Code."""
    if headless:
        qr_prompt = page.get_by_text("Escaneie para entrar", exact=False).or_(
            page.get_by_text("Scan to log in", exact=False)
        )
        # Aguarda até 35s pela lista de conversas, mas aborta rápido se a tela de QR aparecer
        elapsed = 0
        step_ms = 500
        while elapsed < 35000:
            if page.locator(chat_list_selector).first.is_visible():
                logger.info("Sessão do WhatsApp Web autenticada.")
                return
            if qr_prompt.first.is_visible():
                raise WhatsAppSendError(
                    "Sessão do WhatsApp Web desconectada (QR Code exibido). "
                    "Clique em 'Parear WhatsApp (QR Code)' para conectar novamente."
                )
            page.wait_for_timeout(step_ms)
            elapsed += step_ms
        raise WhatsAppSendError(
            "Sessão do WhatsApp Web não autenticada em modo headless (timeout 35s). "
            "Clique em 'Parear WhatsApp (QR Code)' para validar."
        )

    try:
        page.wait_for_selector(chat_list_selector, state="visible", timeout=20000)
        logger.info("Sessão do WhatsApp Web autenticada.")
        return
    except PlaywrightTimeoutError:
        pass

    logger.info(
        "Sessão ainda não autenticada. Escaneie o QR Code na janela do navegador (aguardando até %ds)...",
        login_qr_timeout_ms // 1000,
    )
    page.wait_for_selector(chat_list_selector, state="visible", timeout=login_qr_timeout_ms)
    logger.info("Pareamento via QR Code concluído com sucesso.")


def _parse_phone_numbers(raw_phones: Any) -> list[str]:
    """Normaliza um ou mais números (string separada por vírgula ou lista) para apenas dígitos."""
    if not raw_phones:
        return []
    if isinstance(raw_phones, list):
        items = [str(item) for item in raw_phones]
    else:
        items = str(raw_phones).split(",")

    numbers: list[str] = []
    for item in items:
        digits = re.sub(r"\D", "", item)
        if digits:
            # Se informou apenas DDD + número (10 ou 11 dígitos), adiciona DDI 55 (Brasil)
            if len(digits) in (10, 11):
                digits = f"55{digits}"
            numbers.append(digits)
    return numbers


def _resolve_targets(wpp_cfg: dict[str, Any]) -> list[tuple[str, str]]:
    """Retorna a lista de destinos configurados: ('group', nome) e/ou ('phone', digitos)."""
    targets: list[tuple[str, str]] = []

    group_name = str(wpp_cfg.get("group_name", "")).strip()
    if group_name and group_name != "Nome Exato do Grupo":
        targets.append(("group", group_name))

    for phone in _parse_phone_numbers(wpp_cfg.get("phone_numbers")):
        targets.append(("phone", phone))

    if not targets:
        raise WhatsAppSendError(
            "Nenhum destino configurado. Preencha 'Grupo WhatsApp' e/ou 'Números WhatsApp' "
            "na interface e clique em 'Salvar Configurações'."
        )
    return targets


def _select_group_by_name(
    page: Page,
    group_name: str,
    search_box_selector: str,
    search_timeout_ms: int,
    logger: logging.Logger,
) -> None:
    """Digita o nome do grupo na caixa de pesquisa do WhatsApp Web e seleciona a conversa."""
    logger.info("Buscando grupo '%s' no WhatsApp Web...", group_name)
    search_box = page.locator(search_box_selector).first
    search_box.wait_for(state="visible", timeout=search_timeout_ms)
    search_box.click()

    page.keyboard.press("Control+A")
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    search_box.fill(group_name)

    group_item = page.locator(f"span[title='{group_name}']").first
    group_item.wait_for(state="visible", timeout=search_timeout_ms)
    group_item.click()

    header_match = page.locator("#main header").filter(has_text=group_name).first
    header_match.wait_for(state="visible", timeout=search_timeout_ms)
    logger.info("Grupo '%s' selecionado e validado.", group_name)


def _open_phone_chat(
    page: Page,
    phone_digits: str,
    wpp_url: str,
    search_timeout_ms: int,
    logger: logging.Logger,
) -> None:
    """Abre conversa direta para um número via URL /send?phone=... (funciona sem contato salvo)."""
    base_url = wpp_url.rstrip("/")
    target_url = f"{base_url}/send?phone={phone_digits}"
    logger.info("Abrindo conversa com o número '%s'...", phone_digits)
    page.goto(target_url, wait_until="domcontentloaded")

    invalid_notice = page.get_by_text("O número de telefone compartilhado", exact=False).or_(
        page.get_by_text("Phone number shared via url is invalid", exact=False)
    )
    chat_input = page.locator("#main footer div[contenteditable='true']").first

    # Aguarda o rodapé do chat abrir (ou aviso de número inválido)
    elapsed = 0
    step_ms = 300
    while elapsed < max(search_timeout_ms, 30000):
        if chat_input.is_visible():
            logger.info("Conversa com '%s' aberta.", phone_digits)
            return
        if invalid_notice.first.is_visible():
            raise WhatsAppSendError(
                f"Número '{phone_digits}' inválido no WhatsApp (verifique DDI+DDD, ex.: 5599984152031)."
            )
        page.wait_for_timeout(step_ms)
        elapsed += step_ms

    chat_input.wait_for(state="visible", timeout=search_timeout_ms)


def _open_target_chat(
    page: Page,
    target_type: str,
    target_value: str,
    wpp_url: str,
    search_box_sel: str,
    search_timeout_ms: int,
    logger: logging.Logger,
) -> None:
    """Abre a conversa do destino configurado (grupo ou número)."""
    if target_type == "group":
        _select_group_by_name(page, target_value, search_box_sel, search_timeout_ms, logger)
    else:
        _open_phone_chat(page, target_value, wpp_url, search_timeout_ms, logger)


def _format_caption(template: str, artifact: ReportArtifact) -> str:
    """Formata a legenda substituindo {relatorio}, {periodo}, {data} e {arquivo}."""
    if not template:
        return ""
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    return template.format(
        relatorio=artifact.label,
        periodo=artifact.period_label,
        data=now_str,
        arquivo=artifact.pdf_path.name,
    )


def _send_artifacts_in_open_chat(
    page: Page,
    target_label: str,
    artifacts: list[ReportArtifact],
    caption_template: str,
    attach_btn_sel: str,
    doc_input_sel: str,
    caption_input_sel: str,
    send_btn_sel: str,
    search_timeout: int,
    send_timeout: int,
    dry_run: bool,
    summary_message: str | None,
    logger: logging.Logger,
) -> None:
    """Anexa e envia os PDFs (e o resumo opcional) na conversa atualmente aberta."""
    file_paths = [str(artifact.pdf_path) for artifact in artifacts]
    names_str = ", ".join(artifact.pdf_path.name for artifact in artifacts)
    logger.info("Anexando %d relatório(s) para '%s': %s", len(file_paths), target_label, names_str)

    page.locator("#main footer div[contenteditable='true']").first.wait_for(
        state="visible", timeout=search_timeout
    )

    attach_btn = _visible_locator(page, attach_btn_sel)
    attach_btn.wait_for(state="visible", timeout=search_timeout)
    attach_btn.click()

    doc_input = page.locator(doc_input_sel).first
    try:
        doc_input.wait_for(state="attached", timeout=3000)
        doc_input.set_input_files(file_paths)
    except PlaywrightTimeoutError:
        doc_menu_item = (
            page.get_by_text("Documento", exact=True)
            .or_(page.get_by_text("Document", exact=True))
            .first
        )
        try:
            doc_menu_item.wait_for(state="visible", timeout=4000)
        except PlaywrightTimeoutError:
            attach_btn.click()
            doc_menu_item.wait_for(state="visible", timeout=search_timeout)

        with page.expect_file_chooser(timeout=search_timeout) as fc_info:
            doc_menu_item.click()
        fc_info.value.set_files(file_paths)

    preview_marker = _visible_locator(
        page,
        "div:has-text('Adicione uma legenda'), div:has-text('Add a caption')",
    )
    preview_marker.wait_for(state="visible", timeout=send_timeout)

    caption_text = _format_caption(caption_template, artifacts[0]) if caption_template else ""
    if caption_text:
        caption_box = _visible_locator(page, caption_input_sel)
        caption_box.wait_for(state="visible", timeout=search_timeout)
        caption_box.click()
        caption_box.fill(caption_text)

    if dry_run:
        logger.info(
            "[DRY-RUN] %d arquivo(s) anexado(s) para '%s'. Parando antes do envio.",
            len(file_paths),
            target_label,
        )
        return

    logger.info("Enviando %d arquivo(s) para '%s'...", len(file_paths), target_label)
    send_btn = _visible_locator(page, send_btn_sel)
    try:
        send_btn.wait_for(state="visible", timeout=3000)
        send_btn.click()
    except PlaywrightTimeoutError:
        page.keyboard.press("Enter")

    preview_marker.wait_for(state="hidden", timeout=send_timeout)

    for artifact in artifacts:
        page.locator("#main").get_by_text(artifact.pdf_path.name).last.wait_for(
            state="visible", timeout=send_timeout
        )
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(3000)
    logger.info("Todos os %d relatório(s) enviados para '%s'!", len(file_paths), target_label)

    if summary_message:
        logger.info("Enviando resumo executivo para '%s'...", target_label)
        _send_text_message_in_open_chat(
            page=page,
            text=summary_message,
            confirm_snippet="Resumo de Faturamento",
            search_timeout=search_timeout,
            send_timeout=send_timeout,
        )
        logger.info("Resumo executivo confirmado e enviado para '%s'.", target_label)


def _send_text_message_in_open_chat(
    page: Page,
    text: str,
    confirm_snippet: str,
    search_timeout: int,
    send_timeout: int,
) -> None:
    """Digita uma mensagem multilinha com Shift+Enter, envia e confirma aparição no chat."""
    msg_box = page.locator("#main footer div[contenteditable='true']").first
    msg_box.wait_for(state="visible", timeout=search_timeout)
    msg_box.click()

    # Limpa eventual rascunho anterior no campo
    page.keyboard.press("Control+A")
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if idx > 0:
            page.keyboard.press("Shift+Enter")
        if line:
            page.keyboard.insert_text(line)

    footer_send = _visible_locator(
        page,
        "#main footer [aria-label='Enviar'], #main footer [aria-label='Send'], #main footer span[data-icon*='send' i]",
    )
    try:
        footer_send.wait_for(state="visible", timeout=2000)
        footer_send.click()
    except PlaywrightTimeoutError:
        page.keyboard.press("Enter")

    # Se o texto ainda permanecer na caixa, força um Enter extra
    page.wait_for_timeout(500)
    try:
        if msg_box.inner_text().strip():
            msg_box.click()
            page.keyboard.press("Enter")
    except Exception:  # noqa: BLE001
        pass

    if confirm_snippet:
        page.locator("#main").get_by_text(confirm_snippet, exact=False).last.wait_for(
            state="visible", timeout=send_timeout
        )
    page.wait_for_timeout(2000)


def pair_whatsapp_session(
    paths: ProjectPaths,
    settings: dict[str, Any],
    logger: logging.Logger,
) -> None:
    """Modo interativo visível (--wpp-login) para escanear o QR Code e validar acesso ao grupo."""
    wpp_cfg = settings.get("whatsapp", {})
    wpp_url = str(wpp_cfg.get("url", "https://web.whatsapp.com"))
    group_name = str(wpp_cfg.get("group_name", "")).strip()
    selectors = wpp_cfg.get("selectors", {})
    timeouts = wpp_cfg.get("timeouts", {})

    login_qr_timeout = int(timeouts.get("login_qr_ms", 120000))
    search_timeout = int(timeouts.get("search_ms", 20000))
    chat_list_sel = str(selectors.get("chat_list_ready", "#pane-side"))
    search_box_sel = str(selectors.get("search_box", "div[contenteditable='true'][data-tab='3']"))

    page: Page | None = None

    try:
        with sync_playwright() as playwright:
            logger.info("Abrindo WhatsApp Web em modo visível para pareamento...")
            context = _open_persistent_context(
                playwright=playwright,
                session_dir=paths.wpp_session_dir,
                headless=False,
                nav_timeout=60000,
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(wpp_url, wait_until="domcontentloaded")

            _wait_for_wpp_authenticated(
                page=page,
                chat_list_selector=chat_list_sel,
                login_qr_timeout_ms=login_qr_timeout,
                headless=False,
                logger=logger,
            )

            if group_name and group_name != "Nome Exato do Grupo":
                _select_group_by_name(
                    page=page,
                    group_name=group_name,
                    search_box_selector=search_box_sel,
                    search_timeout_ms=search_timeout,
                    logger=logger,
                )
                logger.info("Acesso ao grupo '%s' validado com sucesso.", group_name)
            else:
                logger.info("Sessão salva em %s.", paths.wpp_session_dir)

            page.wait_for_timeout(3000)
            context.close()

    except Exception as exc:
        _save_wpp_screenshot(page, paths.logs_dir, logger)
        raise WhatsAppSendError(f"Falha no pareamento do WhatsApp Web: {exc}") from exc


def send_reports_to_whatsapp_group(
    paths: ProjectPaths,
    settings: dict[str, Any],
    artifacts: list[ReportArtifact],
    logger: logging.Logger,
    headless: bool = True,
    dry_run: bool = False,
    summary_message: str | None = None,
) -> None:
    """Envia os relatórios PDF para todos os destinos configurados (grupo e/ou números)."""
    if not artifacts:
        raise WhatsAppSendError("Nenhum arquivo PDF informado para envio.")

    for artifact in artifacts:
        if not artifact.pdf_path.exists():
            raise WhatsAppSendError(f"Arquivo PDF não encontrado: {artifact.pdf_path}")

    wpp_cfg = settings.get("whatsapp", {})
    wpp_url = str(wpp_cfg.get("url", "https://web.whatsapp.com"))
    targets = _resolve_targets(wpp_cfg)

    caption_template = str(wpp_cfg.get("caption_template", ""))
    max_retries = max(1, int(wpp_cfg.get("max_retries", 3)))
    timeouts = wpp_cfg.get("timeouts", {})
    login_qr_timeout = int(timeouts.get("login_qr_ms", 120000))
    search_timeout = int(timeouts.get("search_ms", 20000))
    send_timeout = int(timeouts.get("send_ms", 30000))

    selectors = wpp_cfg.get("selectors", {})
    chat_list_sel = str(selectors.get("chat_list_ready", "#pane-side"))
    search_box_sel = str(selectors.get("search_box", "div[contenteditable='true'][data-tab='3']"))
    attach_btn_sel = str(selectors.get("attach_button", "button[aria-label='Anexar']"))
    doc_input_sel = str(selectors.get("document_input", "input[type='file'][accept='*']"))
    caption_input_sel = str(selectors.get("caption_input", "div[contenteditable='true'][data-tab='10']"))
    send_btn_sel = str(selectors.get("send_button", "span[data-icon='send']"))

    last_error: Exception | None = None
    targets_desc = ", ".join(val for _, val in targets)

    for attempt in range(1, max_retries + 1):
        page: Page | None = None
        with sync_playwright() as playwright:
            try:
                logger.info(
                    "Tentativa %d/%d de envio de %d relatório(s) para [%s] (headless=%s, dry_run=%s)...",
                    attempt,
                    max_retries,
                    len(artifacts),
                    targets_desc,
                    headless,
                    dry_run,
                )

                context = _open_persistent_context(
                    playwright=playwright,
                    session_dir=paths.wpp_session_dir,
                    headless=headless,
                    nav_timeout=60000,
                )
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(wpp_url, wait_until="domcontentloaded")

                _wait_for_wpp_authenticated(
                    page=page,
                    chat_list_selector=chat_list_sel,
                    login_qr_timeout_ms=login_qr_timeout,
                    headless=headless,
                    logger=logger,
                )

                for idx, (target_type, target_value) in enumerate(targets):
                    _open_target_chat(
                        page=page,
                        target_type=target_type,
                        target_value=target_value,
                        wpp_url=wpp_url,
                        search_box_sel=search_box_sel,
                        search_timeout_ms=search_timeout,
                        logger=logger,
                    )
                    if target_type == "phone":
                        # Após navegar via URL direta, aguarda lista/sessão estabilizar
                        page.wait_for_selector(chat_list_sel, state="visible", timeout=search_timeout)

                    _send_artifacts_in_open_chat(
                        page=page,
                        target_label=target_value,
                        artifacts=artifacts,
                        caption_template=caption_template,
                        attach_btn_sel=attach_btn_sel,
                        doc_input_sel=doc_input_sel,
                        caption_input_sel=caption_input_sel,
                        send_btn_sel=send_btn_sel,
                        search_timeout=search_timeout,
                        send_timeout=send_timeout,
                        dry_run=dry_run,
                        summary_message=summary_message,
                        logger=logger,
                    )
                    if dry_run and idx == 0:
                        break

                context.close()
                return

            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("Falha na tentativa %d/%d no WhatsApp Web: %s", attempt, max_retries, exc)
                if "has been closed" in str(exc):
                    raise WhatsAppSendError(
                        "A janela do navegador foi fechada antes da conclusão do envio."
                    ) from exc
                _save_wpp_screenshot(page, paths.logs_dir, logger)

    raise WhatsAppSendError(
        f"Não foi possível enviar os relatórios após {max_retries} tentativas. Último erro: {last_error}"
    ) from last_error


def send_alert_to_whatsapp_group(
    paths: ProjectPaths,
    settings: dict[str, Any],
    alert_message: str,
    logger: logging.Logger,
    headless: bool = True,
) -> None:
    """Envia uma mensagem de alerta (ex.: ERP fora do ar) para todos os destinos configurados."""
    wpp_cfg = settings.get("whatsapp", {})
    wpp_url = str(wpp_cfg.get("url", "https://web.whatsapp.com"))
    try:
        targets = _resolve_targets(wpp_cfg)
    except WhatsAppSendError as exc:
        logger.warning("Alerta não enviado: %s", exc)
        return

    timeouts = wpp_cfg.get("timeouts", {})
    login_qr_timeout = int(timeouts.get("login_qr_ms", 120000))
    search_timeout = int(timeouts.get("search_ms", 20000))
    selectors = wpp_cfg.get("selectors", {})
    chat_list_sel = str(selectors.get("chat_list_ready", "#pane-side"))
    search_box_sel = str(selectors.get("search_box", "div[contenteditable='true'][data-tab='3']"))

    page: Page | None = None
    with sync_playwright() as playwright:
        try:
            context = _open_persistent_context(
                playwright=playwright,
                session_dir=paths.wpp_session_dir,
                headless=headless,
                nav_timeout=60000,
            )
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(wpp_url, wait_until="domcontentloaded")

            _wait_for_wpp_authenticated(
                page=page,
                chat_list_selector=chat_list_sel,
                login_qr_timeout_ms=login_qr_timeout,
                headless=headless,
                logger=logger,
            )

            for target_type, target_value in targets:
                _open_target_chat(
                    page=page,
                    target_type=target_type,
                    target_value=target_value,
                    wpp_url=wpp_url,
                    search_box_sel=search_box_sel,
                    search_timeout_ms=search_timeout,
                    logger=logger,
                )
                _send_text_message_in_open_chat(
                    page=page,
                    text=alert_message,
                    confirm_snippet="Alerta DisparoFaturamento",
                    search_timeout=search_timeout,
                    send_timeout=30000,
                )
                logger.info("Alerta de falha enviado para '%s'.", target_value)

            context.close()
        except Exception as exc:  # noqa: BLE001
            _save_wpp_screenshot(page, paths.logs_dir, logger)
            logger.warning("Não foi possível enviar alerta pelo WhatsApp Web: %s", exc)
