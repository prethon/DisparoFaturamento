"""Interface gráfica simplificada (Tkinter) para configurar, agendar e executar a automação."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext, ttk
from typing import Any

import yaml
from dotenv import dotenv_values

from src.config import ProjectPaths, build_project_paths
from src.updater import get_local_version


def _ensure_config_files(paths: ProjectPaths) -> None:
    """Garante que .env e config/settings.yaml existam a partir dos arquivos de exemplo."""
    if not paths.env_file.exists():
        example_env = paths.root / ".env.example"
        if example_env.exists():
            shutil.copy2(example_env, paths.env_file)

    if not paths.settings_file.exists() and paths.settings_example_file.exists():
        shutil.copy2(paths.settings_example_file, paths.settings_file)


class AutomationGUI:
    """Janela principal simplificada da automação DisparoFaturamento."""

    def __init__(self, root_window: tk.Tk, paths: ProjectPaths) -> None:
        self.root = root_window
        self.paths = paths
        self.is_running = False

        _ensure_config_files(self.paths)

        version_str = get_local_version(self.paths)
        self.root.title(f"DisparoFaturamento v{version_str} - Automação Diária")
        self.root.geometry("760x620")
        self.root.minsize(680, 540)

        self._build_widgets()
        self._load_current_config()

    def _build_widgets(self) -> None:
        """Constrói apenas os controles essenciais para o uso diário."""
        main_frame = ttk.Frame(self.root, padding=14)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Seção 1: Configuração
        cfg_frame = ttk.LabelFrame(main_frame, text="Configurações", padding=10)
        cfg_frame.pack(fill=tk.X, pady=(0, 10))
        cfg_frame.columnconfigure(1, weight=1)

        self.var_erp_url = tk.StringVar()
        self.var_username = tk.StringVar()
        self.var_password = tk.StringVar()
        self.var_group_name = tk.StringVar()
        self.var_phone_numbers = tk.StringVar()
        self.var_hour = tk.StringVar(value="01")
        self.var_minute = tk.StringVar(value="00")
        self.var_headless = tk.BooleanVar(value=True)

        fields = [
            ("URL do ERP:", self.var_erp_url, False),
            ("Usuário ERP:", self.var_username, False),
            ("Senha ERP:", self.var_password, True),
            ("Grupo WhatsApp (opcional):", self.var_group_name, False),
            ("Números WhatsApp (opcional, vírgula):", self.var_phone_numbers, False),
        ]

        for row_idx, (label_text, var, is_secret) in enumerate(fields):
            ttk.Label(cfg_frame, text=label_text).grid(row=row_idx, column=0, sticky=tk.W, padx=(0, 8), pady=4)
            entry = ttk.Entry(cfg_frame, textvariable=var, show="*" if is_secret else "")
            entry.grid(row=row_idx, column=1, sticky=tk.EW, pady=4)

        # Seletor de horário diário (HH:MM)
        time_row = len(fields)
        ttk.Label(cfg_frame, text="Horário do envio diário:").grid(
            row=time_row, column=0, sticky=tk.W, padx=(0, 8), pady=4
        )
        time_box = ttk.Frame(cfg_frame)
        time_box.grid(row=time_row, column=1, sticky=tk.W, pady=4)

        hours = [f"{h:02d}" for h in range(24)]
        minutes = [f"{m:02d}" for m in range(60)]
        ttk.Combobox(time_box, textvariable=self.var_hour, values=hours, width=4, state="readonly").pack(side=tk.LEFT)
        ttk.Label(time_box, text=" : ").pack(side=tk.LEFT)
        ttk.Combobox(time_box, textvariable=self.var_minute, values=minutes, width=4, state="readonly").pack(
            side=tk.LEFT
        )
        ttk.Label(time_box, text="  (24h)").pack(side=tk.LEFT)

        cfg_btn_frame = ttk.Frame(cfg_frame)
        cfg_btn_frame.grid(row=time_row + 1, column=0, columnspan=2, sticky=tk.EW, pady=(8, 0))
        ttk.Button(cfg_btn_frame, text="Salvar Configurações", command=self._save_config).pack(side=tk.LEFT)

        # Seção 2: Ações Principais
        actions_frame = ttk.LabelFrame(main_frame, text="Operação", padding=10)
        actions_frame.pack(fill=tk.X, pady=(0, 10))

        btn_row = ttk.Frame(actions_frame)
        btn_row.pack(fill=tk.X)

        self.btn_wpp_login = ttk.Button(
            btn_row,
            text="Parear WhatsApp (QR Code)",
            command=lambda: self._run_cli_action(["--wpp-login"], "Pareamento WhatsApp Web"),
        )
        self.btn_wpp_login.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_run_all = ttk.Button(
            btn_row,
            text="Executar Envio Agora",
            command=self._run_full_flow,
        )
        self.btn_run_all.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_schedule = ttk.Button(
            btn_row,
            text="Agendar Envio Diário",
            command=self._schedule_daily,
        )
        self.btn_schedule.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_update = ttk.Button(
            btn_row,
            text="Atualizar Sistema",
            command=lambda: self._run_cli_action(["--update"], "Atualização via GitHub"),
        )
        self.btn_update.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Checkbutton(btn_row, text="Modo Oculto (Headless)", variable=self.var_headless).pack(side=tk.LEFT)

        self.action_buttons = [
            self.btn_wpp_login,
            self.btn_run_all,
            self.btn_schedule,
            self.btn_update,
        ]

        # Seção 3: Logs
        log_frame = ttk.LabelFrame(main_frame, text="Logs de Execução", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_text = scrolledtext.ScrolledText(log_frame, wrap=tk.WORD, state=tk.DISABLED, height=14)
        self.log_text.pack(fill=tk.BOTH, expand=True)

        bottom_bar = ttk.Frame(log_frame)
        bottom_bar.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(bottom_bar, text="Limpar Logs da Tela", command=self._clear_logs).pack(side=tk.RIGHT)

    def _get_selected_time(self) -> str:
        """Retorna o horário selecionado no formato HH:MM validado."""
        time_str = f"{self.var_hour.get().strip().zfill(2)}:{self.var_minute.get().strip().zfill(2)}"
        if not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", time_str):
            raise ValueError(f"Horário inválido: {time_str}. Use o formato HH:MM (00:00 a 23:59).")
        return time_str

    def _load_current_config(self) -> None:
        """Carrega valores atuais do .env e config/settings.yaml."""
        env_data = dotenv_values(self.paths.env_file) if self.paths.env_file.exists() else {}
        self.var_username.set(str(env_data.get("ERP_USERNAME") or ""))
        self.var_password.set(str(env_data.get("ERP_PASSWORD") or ""))

        if self.paths.settings_file.exists():
            with self.paths.settings_file.open("r", encoding="utf-8") as file:
                settings: dict[str, Any] = yaml.safe_load(file) or {}
            erp_cfg = settings.get("erp", {})
            wpp_cfg = settings.get("whatsapp", {})
            sched_cfg = settings.get("schedule", {})

            self.var_erp_url.set(str(erp_cfg.get("url", "")))
            self.var_group_name.set(str(wpp_cfg.get("group_name", "")))
            raw_phones = wpp_cfg.get("phone_numbers", "")
            if isinstance(raw_phones, list):
                raw_phones = ", ".join(str(p) for p in raw_phones)
            self.var_phone_numbers.set(str(raw_phones or ""))

            daily_time = str(sched_cfg.get("daily_time", "01:00")).strip()
            if re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", daily_time):
                hh, mm = daily_time.split(":")
                self.var_hour.set(hh)
                self.var_minute.set(mm)

    def _save_config(self, show_popup: bool = True) -> bool:
        """Salva credenciais no .env e campos principais no config/settings.yaml."""
        try:
            _ensure_config_files(self.paths)
            daily_time = self._get_selected_time()

            env_content = (
                f"ERP_USERNAME={self.var_username.get().strip()}\n"
                f"ERP_PASSWORD={self.var_password.get().strip()}\n"
            )
            self.paths.env_file.write_text(env_content, encoding="utf-8")

            settings: dict[str, Any] = {}
            if self.paths.settings_file.exists():
                with self.paths.settings_file.open("r", encoding="utf-8") as file:
                    settings = yaml.safe_load(file) or {}

            settings.setdefault("erp", {})
            settings.setdefault("whatsapp", {})
            settings.setdefault("schedule", {})
            settings["erp"]["url"] = self.var_erp_url.get().strip()
            settings["whatsapp"]["group_name"] = self.var_group_name.get().strip()
            settings["whatsapp"]["phone_numbers"] = self.var_phone_numbers.get().strip()
            settings["schedule"]["daily_time"] = daily_time

            with self.paths.settings_file.open("w", encoding="utf-8") as file:
                yaml.safe_dump(settings, file, allow_unicode=True, sort_keys=False)

            self._append_log(f"[GUI] Configurações salvas (horário diário: {daily_time}).\n")
            if show_popup:
                messagebox.showinfo("Sucesso", "Configurações salvas com sucesso!")
            return True
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Erro ao salvar", str(exc))
            return False

    def _append_log(self, text: str) -> None:
        """Adiciona texto ao painel de logs de forma segura na thread da UI."""
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_logs(self) -> None:
        """Limpa o conteúdo visual da caixa de logs."""
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _set_buttons_state(self, enabled: bool) -> None:
        """Habilita ou desabilita os botões de ação durante uma execução."""
        state = tk.NORMAL if enabled else tk.DISABLED
        for btn in self.action_buttons:
            btn.configure(state=state)

    def _run_full_flow(self) -> None:
        """Executa o fluxo completo respeitando a opção de modo oculto."""
        args = ["--headless"] if self.var_headless.get() else []
        self._run_cli_action(args, "Envio Completo (ERP -> WhatsApp Web)")

    def _schedule_daily(self) -> None:
        """Salva o horário escolhido e configura o agendamento diário no sistema."""
        if not self._save_config(show_popup=False):
            return

        daily_time = self._get_selected_time()
        script_name = "agendar_01h.bat" if sys.platform.startswith("win") else "agendar_01h.sh"
        script_path = self.paths.root / script_name
        if not script_path.exists():
            messagebox.showerror("Erro", f"Script de agendamento não encontrado: {script_path}")
            return

        try:
            cmd = (
                [str(script_path), daily_time]
                if sys.platform.startswith("win")
                else ["bash", str(script_path), daily_time]
            )
            result = subprocess.run(
                cmd,
                cwd=str(self.paths.root),
                capture_output=True,
                text=True,
                encoding="cp850" if sys.platform.startswith("win") else "utf-8",
                errors="replace",
                check=False,
            )
            output = (result.stdout or "") + (result.stderr or "")
            self._append_log(f"\n=== Agendamento Diário ({daily_time}) ===\n{output}\n")
            if result.returncode == 0:
                messagebox.showinfo("Agendado", f"Automação agendada para todo dia às {daily_time}!")
            else:
                messagebox.showerror("Erro ao agendar", output or "Falha ao configurar agendamento.")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Erro ao agendar", str(exc))

    def _run_cli_action(self, cli_args: list[str], label: str) -> None:
        """Executa main.py em subprocesso separado e exibe a saída em tempo real."""
        if self.is_running:
            messagebox.showwarning("Em execução", "Aguarde a tarefa atual terminar.")
            return

        self.is_running = True
        self._set_buttons_state(False)
        self._append_log(f"\n=== Iniciando: {label} ===\n")

        def worker() -> None:
            env = os.environ.copy()
            env["PLAYWRIGHT_BROWSERS_PATH"] = str(self.paths.browsers_dir)
            env["PYTHONUNBUFFERED"] = "1"

            cmd = [sys.executable, str(self.paths.root / "main.py"), *cli_args]
            try:
                process = subprocess.Popen(
                    cmd,
                    cwd=str(self.paths.root),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                assert process.stdout is not None
                for line in process.stdout:
                    self.root.after(0, self._append_log, line)

                return_code = process.wait()
                self.root.after(0, self._append_log, f"=== Finalizado (código {return_code}) ===\n")
            except Exception as exc:  # noqa: BLE001
                self.root.after(0, self._append_log, f"[ERRO] {exc}\n")
            finally:
                self.root.after(0, self._on_worker_done)

        threading.Thread(target=worker, daemon=True).start()

    def _on_worker_done(self) -> None:
        """Restaura os botões após o término da execução em segundo plano."""
        self.is_running = False
        self._set_buttons_state(True)


def launch_gui(base_dir: Path | None = None) -> int:
    """Inicializa a interface gráfica principal."""
    paths = build_project_paths(base_dir=base_dir)
    root_window = tk.Tk()
    AutomationGUI(root_window=root_window, paths=paths)
    root_window.mainloop()
    return 0
