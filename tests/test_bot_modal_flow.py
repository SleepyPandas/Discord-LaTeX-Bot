import asyncio
import importlib
import os
import sys
import types
import unittest
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _install_bot_import_stubs() -> None:
    dotenv_module = types.ModuleType("dotenv")
    dotenv_module.load_dotenv = lambda: None

    logging_config_module = types.ModuleType("logging_config")
    logging_config_module.configure_logging = lambda: None

    latex_module_stub = types.ModuleType("latex_module")
    latex_module_stub.text_to_latex = lambda *args, **kwargs: True
    latex_module_stub.MAX_LATEX_INPUT_CHARS = 4000

    metrics_store_module = types.ModuleType("metrics_store")
    metrics_store_module.init_metrics_db = lambda *args, **kwargs: None
    metrics_store_module.record_latex_event = lambda *args, **kwargs: None
    metrics_store_module.get_render_by_message_id = lambda *args, **kwargs: None

    discord_module = types.ModuleType("discord")

    class DummyTextInput:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.default = ""
            self.value = ""

    class DummyModal:
        def __init__(self, *, title=None):
            self.title = title

    class DummyView:
        def __init__(self, *, timeout=None):
            self.timeout = timeout
            self.children = []

        def add_item(self, item):
            self.children.append(item)
            return self

    class DummyButtonStyle:
        primary = "primary"
        danger = "danger"
        link = "link"
        secondary = "secondary"

    class DummyTextStyle:
        long = "long"

    class DummyColor:
        @staticmethod
        def red():
            return "red"

        @staticmethod
        def blue():
            return "blue"

        @staticmethod
        def orange():
            return "orange"

        @staticmethod
        def green():
            return "green"

    class DummyActivityType:
        playing = "playing"

    class DummyActivity:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class DummyIntents:
        def __init__(self):
            self.message_content = False
            self.guilds = True

        @staticmethod
        def default():
            return DummyIntents()

    class DummyEmbed:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            self.fields = []

        def set_image(self, **kwargs):
            self.image_kwargs = kwargs
            return self

        def set_author(self, **kwargs):
            self.author_kwargs = kwargs
            return self

        def add_field(self, **kwargs):
            self.fields.append(kwargs)
            return self

        def set_footer(self, **kwargs):
            self.footer_kwargs = kwargs
            return self

    class DummyFile:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class DummyButton:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    def dummy_button(*args, **kwargs):
        def decorator(func):
            return func

        return decorator

    class DummyTree:
        def command(self, *args, **kwargs):
            def decorator(func):
                return func

            return decorator

        async def sync(self):
            return []

    class DummyLoop:
        def __init__(self, coro):
            self.coro = coro
            self._running = False
            self._before_loop = None

        def before_loop(self, func):
            self._before_loop = func
            return func

        def start(self):
            self._running = True

        def is_running(self):
            return self._running

    def dummy_loop(*args, **kwargs):
        def decorator(func):
            return DummyLoop(func)

        return decorator

    class DummyBot:
        def __init__(self, *args, **kwargs):
            self.tree = DummyTree()
            self.user = "stub-bot"
            self.guilds = []
            self.users = []
            self._ready = False

        def event(self, func):
            return func

        async def setup_hook(self):
            return None

        def add_view(self, view, **kwargs):
            if not hasattr(self, "added_views"):
                self.added_views = []
            self.added_views.append(view)
            return None

        async def close(self):
            return None

        async def change_presence(self, *args, **kwargs):
            return None

        async def wait_until_ready(self):
            return None

        def is_ready(self):
            return self._ready

        def run(self, *args, **kwargs):
            return None

    class DummyChoice:
        def __init__(self, *, name, value):
            self.name = name
            self.value = value

        # Real `app_commands.Choice` is generic; bot.py annotates `Choice[int]`.
        def __class_getitem__(cls, _item):
            return cls

    app_commands_module = types.SimpleNamespace(
        allowed_contexts=lambda **kwargs: (lambda func: func),
        allowed_installs=lambda **kwargs: (lambda func: func),
        describe=lambda **kwargs: (lambda func: func),
        choices=lambda **kwargs: (lambda func: func),
        Choice=DummyChoice,
    )

    ui_module = types.SimpleNamespace(
        Modal=DummyModal,
        View=DummyView,
        TextInput=DummyTextInput,
        button=dummy_button,
        Button=DummyButton,
    )

    discord_module.ui = ui_module
    discord_module.TextStyle = DummyTextStyle
    discord_module.ButtonStyle = DummyButtonStyle
    discord_module.ActivityType = DummyActivityType
    discord_module.Activity = DummyActivity
    discord_module.Intents = DummyIntents
    discord_module.Color = DummyColor
    discord_module.Embed = DummyEmbed
    discord_module.File = DummyFile
    discord_module.Interaction = object
    discord_module.Message = object
    discord_module.app_commands = app_commands_module

    ext_module = types.ModuleType("discord.ext")
    commands_module = types.ModuleType("discord.ext.commands")
    tasks_module = types.ModuleType("discord.ext.tasks")
    commands_module.Bot = DummyBot
    tasks_module.loop = dummy_loop

    sys.modules["dotenv"] = dotenv_module
    sys.modules["logging_config"] = logging_config_module
    sys.modules["latex_module"] = latex_module_stub
    sys.modules["metrics_store"] = metrics_store_module
    sys.modules["discord"] = discord_module
    sys.modules["discord.ext"] = ext_module
    sys.modules["discord.ext.commands"] = commands_module
    sys.modules["discord.ext.tasks"] = tasks_module


def _import_bot_module(
    *,
    env_overrides: dict[str, str] | None = None,
    env_removals: tuple[str, ...] = (),
):
    _install_bot_import_stubs()
    sys.modules.pop("bot", None)
    patched_env = dict(os.environ)
    for key in env_removals:
        patched_env.pop(key, None)
    if env_overrides:
        patched_env.update(env_overrides)

    with patch.dict(os.environ, patched_env, clear=True):
        return importlib.import_module("bot")


class BotModalFlowTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bot = _import_bot_module(
            env_removals=("LATEX_COMPILE_CONCURRENCY", "LATEX_MAX_QUEUE")
        )

    @classmethod
    def tearDownClass(cls):
        cls.bot.executor.shutdown(wait=False, cancel_futures=True)

    def setUp(self):
        self.bot._warned_missing_heartbeat_url = False
        self.bot.bot._health_runner = None
        self.bot.bot._ready = False

    def test_latex_command_opens_entry_modal(self):
        interaction = SimpleNamespace(response=SimpleNamespace(send_modal=AsyncMock()))

        asyncio.run(self.bot.latex(interaction))

        interaction.response.send_modal.assert_awaited_once()
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, self.bot.LatexCodeModal)
        self.assertEqual(modal.title, "Enter LaTeX Code")
        self.assertEqual(modal.latex_input.default, "")
        self.assertEqual(
            modal.latex_input.kwargs["max_length"],
            self.bot.DISCORD_MODAL_LATEX_INPUT_CHARS,
        )

    def test_bot_uses_default_non_privileged_intents(self):
        self.assertTrue(self.bot.intents.guilds)
        self.assertFalse(self.bot.intents.message_content)

    def test_format_compile_error_description_returns_plain_text_for_friendly_errors(self):
        message = "Input too long: Max is 3000 characters."

        result = self.bot._format_compile_error_description(message)

        self.assertEqual(result, message)

    def test_format_compile_error_description_wraps_technical_errors_in_code_block(self):
        message = "Internal compiler failure"

        result = self.bot._format_compile_error_description(message)

        self.assertEqual(result, "```yaml\nInternal compiler failure\n```")

    def test_format_compile_error_description_keeps_friendly_latex_errors_plain_text(self):
        message = "LaTeX syntax error (line 1): Missing `}` to finish `\\frac{...}{...}`."

        result = self.bot._format_compile_error_description(message)

        self.assertEqual(result, message)

    def test_format_compile_error_description_preserves_snippet_codeblock(self):
        message = (
            "LaTeX syntax error (line 3): Missing `}` to finish `\\frac{...}{...}`.\n"
            "```text\n"
            "  2 | line 2\n"
            "> 3 | line 3\n"
            "  4 | line 4\n"
            "```"
        )

        result = self.bot._format_compile_error_description(message)

        self.assertEqual(result, message)

    def test_format_compile_error_description_caps_oversized_messages_at_embed_limit(self):
        long_technical_error = "Error: " + "A" * 5000
        result = self.bot._format_compile_error_description(long_technical_error)
        self.assertLessEqual(len(result), 4096)
        self.assertTrue(result.startswith("```yaml\n"))
        self.assertTrue(result.endswith("\n```"))
        self.assertIn("...\n```", result)

    def test_modal_submit_routes_to_existing_compile_handler(self):
        interaction = SimpleNamespace()
        modal = self.bot.LatexCodeModal(original_code="")
        modal.latex_input.value = r"\frac{1}{2}"

        with patch.object(
            self.bot, "handle_latex_compilation", new=AsyncMock()
        ) as mock_handler:
            asyncio.run(modal.on_submit(interaction))

        mock_handler.assert_awaited_once_with(
            interaction, r"\frac{1}{2}", source="modal", dpi=self.bot.DEFAULT_DPI
        )

    def test_modal_submit_preserves_custom_dpi(self):
        interaction = SimpleNamespace()
        modal = self.bot.LatexCodeModal(original_code="", dpi=150)
        modal.latex_input.value = r"\alpha"

        with patch.object(
            self.bot, "handle_latex_compilation", new=AsyncMock()
        ) as mock_handler:
            asyncio.run(modal.on_submit(interaction))

        mock_handler.assert_awaited_once_with(
            interaction, r"\alpha", source="modal", dpi=150
        )

    def test_resolve_render_dpi_maps_size_presets(self):
        self.assertEqual(self.bot._resolve_render_dpi(None), 300)
        for choice in self.bot.RENDER_SIZE_CHOICES:
            self.assertEqual(
                self.bot._resolve_render_dpi(choice),
                choice.value,
            )
        expected = {"Small": 150, "Normal": 225, "Large": 300, "Huge": 450}
        actual = {choice.name: choice.value for choice in self.bot.RENDER_SIZE_CHOICES}
        self.assertEqual(actual, expected)

    def test_latex_command_opens_modal_with_selected_size(self):
        interaction = SimpleNamespace(response=SimpleNamespace(send_modal=AsyncMock()))
        size = self.bot.app_commands.Choice(name="Huge", value=450)

        asyncio.run(self.bot.latex(interaction, size=size))

        interaction.response.send_modal.assert_awaited_once()
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, self.bot.LatexCodeModal)
        self.assertEqual(modal.dpi, 450)

    def test_latex_inline_command_routes_to_compile_handler(self):
        interaction = SimpleNamespace()

        with patch.object(
            self.bot, "handle_latex_compilation", new=AsyncMock()
        ) as mock_handler:
            asyncio.run(self.bot.latex_inline(interaction, r"\alpha+\beta"))

        mock_handler.assert_awaited_once_with(
            interaction,
            r"\alpha+\beta",
            source="inline",
            dpi=self.bot.DEFAULT_DPI,
        )

    def test_latex_inline_command_passes_selected_size_dpi(self):
        interaction = SimpleNamespace()
        size = self.bot.app_commands.Choice(name="Small", value=150)

        with patch.object(
            self.bot, "handle_latex_compilation", new=AsyncMock()
        ) as mock_handler:
            asyncio.run(
                self.bot.latex_inline(interaction, r"\beta", size=size)
            )

        mock_handler.assert_awaited_once_with(
            interaction, r"\beta", source="inline", dpi=150
        )

    def test_fix_code_button_opens_prefilled_modal(self):
        view = self.bot.FixCodeView("latex \\alpha + \\beta", dpi=225)
        interaction = SimpleNamespace(response=SimpleNamespace(send_modal=AsyncMock()))

        asyncio.run(view.fix_code_button(interaction, object()))

        interaction.response.send_modal.assert_awaited_once()
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, self.bot.LatexCodeModal)
        self.assertEqual(modal.title, "Fix LaTeX Code")
        self.assertEqual(modal.latex_input.default, r"latex \alpha + \beta")
        self.assertEqual(modal.dpi, 225)

    def test_handle_latex_compilation_records_latex_code_on_failure(self):
        interaction = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
            user=SimpleNamespace(id=999),
        )
        with patch.object(
            self.bot.compile_queue,
            "execute",
            new=AsyncMock(return_value=("LaTeX syntax error: syntax issue", 50)),
        ), patch.object(self.bot, "_safe_record_latex_event") as mock_record:
            asyncio.run(
                self.bot.handle_latex_compilation(
                    interaction, r"\undefined_command", source="modal"
                )
            )

        mock_record.assert_called_once_with(
            source="modal",
            status="compile_error",
            dpi=300,
            user_id=999,
            error_message="LaTeX syntax error: syntax issue",
            duration_ms=50,
            latex_code=r"\undefined_command",
        )

    def test_handle_latex_compilation_records_latex_code_on_timeout(self):
        interaction = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
            user=SimpleNamespace(id=888),
        )
        with patch.object(
            self.bot.compile_queue,
            "execute",
            new=AsyncMock(side_effect=asyncio.TimeoutError()),
        ), patch.object(self.bot, "_safe_record_latex_event") as mock_record:
            asyncio.run(
                self.bot.handle_latex_compilation(
                    interaction, r"\huge \int", source="modal"
                )
            )

        mock_record.assert_called_once_with(
            source="modal",
            status="timeout",
            dpi=300,
            user_id=888,
            error_message="LaTeX compilation timed out",
            latex_code=r"\huge \int",
        )

    def test_handle_latex_compilation_attaches_edit_render_view_and_records_message_id(self):
        sent_message = SimpleNamespace(id=424242)
        interaction = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock(return_value=sent_message)),
            user=SimpleNamespace(id=555),
        )
        with patch.object(
            self.bot.compile_queue,
            "execute",
            new=AsyncMock(return_value=(True, 85)),
        ), patch.object(
            self.bot, "_safe_record_latex_event"
        ) as mock_record, patch.object(self.bot.os, "remove"):
            asyncio.run(
                self.bot.handle_latex_compilation(
                    interaction, r"\frac{a}{b}", source="modal"
                )
            )

        interaction.followup.send.assert_awaited_once()
        send_kwargs = interaction.followup.send.await_args.kwargs
        self.assertIsInstance(send_kwargs["view"], self.bot.EditRenderView)
        self.assertEqual(send_kwargs["view"].latex_code, r"\frac{a}{b}")
        self.assertEqual(send_kwargs["view"].dpi, 300)
        self.assertEqual(
            send_kwargs["view"].timeout,
            self.bot.EDIT_RENDER_VIEW_CACHE_TIMEOUT_SECONDS,
        )
        self.assertIsNone(self.bot.EditRenderView().timeout)
        self.assertTrue(send_kwargs["wait"])
        mock_record.assert_called_once_with(
            source="modal",
            status="success",
            dpi=300,
            user_id=555,
            duration_ms=85,
            latex_code=r"\frac{a}{b}",
            message_id=424242,
        )

    def test_handle_latex_compilation_uses_requested_dpi(self):
        sent_message = SimpleNamespace(id=777)
        interaction = SimpleNamespace(
            response=SimpleNamespace(is_done=lambda: True, defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock(return_value=sent_message)),
            user=SimpleNamespace(id=555),
        )
        with patch.object(
            self.bot.compile_queue,
            "execute",
            new=AsyncMock(return_value=(True, 40)),
        ) as mock_execute, patch.object(
            self.bot, "_safe_record_latex_event"
        ) as mock_record, patch.object(self.bot.os, "remove"):
            asyncio.run(
                self.bot.handle_latex_compilation(
                    interaction, r"x^2", source="inline", dpi=450
                )
            )

        execute_kwargs = mock_execute.await_args.kwargs
        self.assertEqual(execute_kwargs["dpi"], 450)
        self.assertEqual(mock_execute.await_args.args[4], 450)
        self.assertEqual(mock_record.call_args.kwargs["dpi"], 450)
        self.assertEqual(
            interaction.followup.send.await_args.kwargs["view"].dpi,
            450,
        )

    def test_edit_render_button_opens_prefilled_modal(self):
        message = SimpleNamespace(id=12345)
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=555),
            message=message,
            response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()),
        )
        view = self.bot.EditRenderView()

        with patch.object(
            self.bot,
            "get_render_by_message_id",
            return_value={
                "latex_code": r"\sum_{i=1}^n i",
                "user_id": "555",
                "message_id": "12345",
                "dpi": 225,
            },
        ):
            asyncio.run(view.edit_render_button(interaction, object()))

        interaction.response.send_modal.assert_awaited_once()
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertIsInstance(modal, self.bot.LatexCodeModal)
        self.assertEqual(modal.title, "Edit LaTeX Code")
        self.assertEqual(modal.latex_input.default, r"\sum_{i=1}^n i")
        self.assertEqual(modal.dpi, 225)

    def test_edit_render_button_keeps_cached_dpi_without_db_lookup(self):
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=555),
            message=SimpleNamespace(id=1),
            response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()),
        )
        view = self.bot.EditRenderView(r"\gamma", dpi=150)

        with patch.object(self.bot, "get_render_by_message_id") as mock_lookup:
            asyncio.run(view.edit_render_button(interaction, object()))

        mock_lookup.assert_not_called()
        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual(modal.dpi, 150)
        self.assertEqual(modal.latex_input.default, r"\gamma")

    def test_edit_render_button_sends_ephemeral_notice_when_source_unavailable(self):
        message = SimpleNamespace(id=99999)
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=555),
            message=message,
            response=SimpleNamespace(send_modal=AsyncMock(), send_message=AsyncMock()),
        )
        view = self.bot.EditRenderView()

        with patch.object(self.bot, "get_render_by_message_id", return_value=None):
            asyncio.run(view.edit_render_button(interaction, object()))

        interaction.response.send_modal.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once_with(
            "Could not find LaTeX source for this message.",
            ephemeral=True,
        )

    def test_help_command_sends_embed_and_link_buttons(self):
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=123),
            response=SimpleNamespace(send_message=AsyncMock()),
        )

        asyncio.run(self.bot.help(interaction))

        interaction.response.send_message.assert_awaited_once()
        embed = interaction.response.send_message.await_args.kwargs["embed"]
        view = interaction.response.send_message.await_args.kwargs["view"]

        self.assertIsNotNone(embed)
        self.assertIsInstance(view, self.bot.HelpLinksView)
        self.assertEqual(len(view.children), 3)
        self.assertEqual(
            view.children[0].kwargs.get("url"),
            "https://github.com/SleepyPandas/Discord-LaTeX-Bot/releases",
        )
        self.assertEqual(
            view.children[1].kwargs.get("url"),
            "https://forms.gle/xzb9CkBjkZqHy95C6",
        )
        self.assertEqual(
            view.children[2].kwargs.get("url"),
            "https://github.com/SleepyPandas/Discord-LaTeX-Bot",
        )
        self.assertEqual(
            embed.footer_kwargs.get("text"),
            f"v{self.bot.__version__} • Created by SleepyPandas",
        )
        commands_field = next(
            field for field in embed.fields if field["name"] == "Commands"
        )
        tips_field = next(field for field in embed.fields if field["name"] == "Tips")
        self.assertIn("/latex [size]", commands_field["value"])
        self.assertIn("Small, Normal, Large (default), or Huge", tips_field["value"])

    def test_collect_user_stats_includes_manual_users_value(self):
        self.bot.bot.guilds = [
            SimpleNamespace(member_count=5),
            SimpleNamespace(member_count=None),
            SimpleNamespace(member_count=7),
        ]
        self.bot.bot.users = [1, 2, 3, 4]

        with patch.object(self.bot, "get_manual_users_count", return_value=13):
            snapshot = self.bot._collect_user_stats()

        self.assertEqual(
            snapshot,
            {
                "users": 25,
                "guilds": 3,
                "guild_users": 12,
                "individual_users": 13,
            },
        )

    def test_on_ready_starts_background_tasks_once(self):
        sync_mock = AsyncMock(return_value=[])
        update_presence_mock = AsyncMock()
        gist_task_mock = SimpleNamespace(
            is_running=Mock(side_effect=[False, True]),
            start=Mock(),
        )
        heartbeat_task_mock = SimpleNamespace(
            is_running=Mock(side_effect=[False, True]),
            start=Mock(),
        )

        with patch.object(self.bot.bot.tree, "sync", sync_mock), patch.object(
            self.bot, "update_presence", update_presence_mock
        ), patch.object(
            self.bot, "update_gist_stats_task", gist_task_mock
        ), patch.object(
            self.bot, "betterstack_heartbeat_task", heartbeat_task_mock
        ):
            asyncio.run(self.bot.on_ready())
            asyncio.run(self.bot.on_ready())

        gist_task_mock.start.assert_called_once()
        heartbeat_task_mock.start.assert_called_once()

    def test_health_endpoint_returns_awake_when_discord_is_ready(self):
        self.bot.bot._ready = True
        request = SimpleNamespace(
            app={self.bot.DISCORD_BOT_APP_KEY: self.bot.bot}
        )

        response = asyncio.run(self.bot.bot_health(request))

        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.text), {"status": "awake"})

    def test_health_endpoint_returns_unavailable_while_starting(self):
        request = SimpleNamespace(
            app={self.bot.DISCORD_BOT_APP_KEY: self.bot.bot}
        )

        response = asyncio.run(self.bot.bot_health(request))

        self.assertEqual(response.status, 503)
        self.assertEqual(json.loads(response.text), {"status": "unavailable"})

    def test_health_endpoint_returns_unavailable_after_disconnect(self):
        self.bot.bot._ready = True
        self.bot.bot._ready = False
        request = SimpleNamespace(
            app={self.bot.DISCORD_BOT_APP_KEY: self.bot.bot}
        )

        response = asyncio.run(self.bot.bot_health(request))

        self.assertEqual(response.status, 503)

    def test_health_server_starts_only_once(self):
        runner = SimpleNamespace(setup=AsyncMock(), cleanup=AsyncMock())
        site = SimpleNamespace(start=AsyncMock())

        with patch.object(
            self.bot.web,
            "AppRunner",
            return_value=runner,
        ) as runner_mock, patch.object(
            self.bot.web,
            "TCPSite",
            return_value=site,
        ) as site_mock:
            asyncio.run(self.bot.bot.start_health_server())
            asyncio.run(self.bot.bot.start_health_server())

        runner_mock.assert_called_once()
        runner.setup.assert_awaited_once()
        site_mock.assert_called_once_with(
            runner,
            self.bot.BOT_HEALTH_HOST,
            self.bot.BOT_HEALTH_PORT,
        )
        site.start.assert_awaited_once()

    def test_health_server_cleanup_runs_when_bot_closes(self):
        runner = SimpleNamespace(cleanup=AsyncMock())
        self.bot.bot._health_runner = runner

        asyncio.run(self.bot.bot.close())

        runner.cleanup.assert_awaited_once()
        self.assertIsNone(self.bot.bot._health_runner)

    def test_invalid_health_port_falls_back_to_default(self):
        bot_module = _import_bot_module(
            env_overrides={"BOT_HEALTH_PORT": "70000"}
        )

        try:
            self.assertEqual(bot_module.BOT_HEALTH_PORT, 8082)
        finally:
            bot_module.executor.shutdown(wait=False, cancel_futures=True)

    def test_betterstack_heartbeat_sends_configured_request(self):
        class FakeResponse:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class FakeSession:
            def __init__(self):
                self.get_calls = []

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def get(self, url):
                self.get_calls.append(url)
                return FakeResponse()

        fake_session = FakeSession()
        heartbeat_url = "https://uptime.betterstack.com/api/v1/heartbeat/test-token"

        with patch.dict(
            os.environ,
            {"BETTERSTACK_HEARTBEAT_URL": heartbeat_url},
            clear=False,
        ), patch.object(
            self.bot.aiohttp,
            "ClientSession",
            return_value=fake_session,
        ):
            result = asyncio.run(self.bot.send_betterstack_heartbeat())

        self.assertTrue(result)
        self.assertEqual(fake_session.get_calls, [heartbeat_url])

    def test_betterstack_heartbeat_skips_missing_configuration(self):
        with patch.dict(
            os.environ,
            {"BETTERSTACK_HEARTBEAT_URL": ""},
            clear=False,
        ), patch.object(self.bot.aiohttp, "ClientSession") as session_mock:
            with self.assertLogs(self.bot.logger, level="WARNING") as logs:
                result = asyncio.run(self.bot.send_betterstack_heartbeat())

        self.assertFalse(result)
        session_mock.assert_not_called()
        self.assertIn("BETTERSTACK_HEARTBEAT_URL is not set", logs.output[0])

    def test_betterstack_heartbeat_handles_http_failure(self):
        class FakeResponse:
            status = 503

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            def get(self, url):
                return FakeResponse()

        with patch.dict(
            os.environ,
            {"BETTERSTACK_HEARTBEAT_URL": "https://example.invalid/heartbeat"},
            clear=False,
        ), patch.object(
            self.bot.aiohttp,
            "ClientSession",
            return_value=FakeSession(),
        ):
            with self.assertLogs(self.bot.logger, level="WARNING") as logs:
                result = asyncio.run(self.bot.send_betterstack_heartbeat())

        self.assertFalse(result)
        self.assertIn("status=503", logs.output[0])

    def test_betterstack_heartbeat_handles_network_failure(self):
        with patch.dict(
            os.environ,
            {"BETTERSTACK_HEARTBEAT_URL": "https://example.invalid/heartbeat"},
            clear=False,
        ), patch.object(
            self.bot.aiohttp,
            "ClientSession",
            side_effect=RuntimeError("network unavailable"),
        ):
            with self.assertLogs(self.bot.logger, level="ERROR") as logs:
                result = asyncio.run(self.bot.send_betterstack_heartbeat())

        self.assertFalse(result)
        self.assertIn("Better Stack heartbeat request failed", logs.output[0])

    def test_bot_defaults_compile_concurrency_for_local_renderer(self):
        bot_module = _import_bot_module(
            env_removals=("LATEX_COMPILE_CONCURRENCY", "LATEX_MAX_QUEUE")
        )

        try:
            self.assertEqual(bot_module.LATEX_COMPILE_CONCURRENCY, 3)
            self.assertEqual(bot_module.compile_queue._max_concurrent, 3)
            self.assertEqual(bot_module.compile_queue._max_queued, 20)
            self.assertEqual(bot_module.executor._max_workers, 3)
        finally:
            bot_module.executor.shutdown(wait=False, cancel_futures=True)

    def test_bot_respects_compile_runtime_overrides(self):
        bot_module = _import_bot_module(
            env_overrides={
                "LATEX_COMPILE_CONCURRENCY": "4",
                "LATEX_MAX_QUEUE": "9",
            }
        )

        try:
            self.assertEqual(bot_module.LATEX_COMPILE_CONCURRENCY, 4)
            self.assertEqual(bot_module.compile_queue._max_concurrent, 4)
            self.assertEqual(bot_module.compile_queue._max_queued, 9)
            self.assertEqual(bot_module.executor._max_workers, 4)
        finally:
            bot_module.executor.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    unittest.main()
