from jarvis_core import plugins
from jarvis_core.conversation_commands import ConversationCommands
from jarvis_core.plugins import PluginCatalog
from jarvis_core.receipts import EffectState
from regression_helpers import proposal
from test_desktop import registry
from test_plugin_run import source
from test_plugins import PluginCase


class CommandCase(PluginCase):
    def setUp(self):
        super().setUp()
        self.calls = []

        def runner(data_dir, name, command, src, arguments, permissions, *, timeout):
            self.calls.append((name, command, arguments))
            return {"timed_out": False, "seconds": 0.1, "exit_code": 0, "truncated": False,
                    "outcome": {"ok": True, "result": "feito"}}

        self.catalog = PluginCatalog(self.data, clock=lambda: self.ticks[0], runner=runner)
        self.registry = registry("plugins", "commands")
        self.commands = ConversationCommands(self.root, self.registry, None, None, None, plugins=self.catalog)
        self.write("teste", source(["network"], self.root / "x"))
        self.confirm(self.review("approve", "teste"), "approve")

    def apply(self, outcome):
        review = outcome["review"]
        return self.commands(
            proposal("commands", "apply", {"request_id": review["request_id"], "payload_hash": review["payload_hash"]})
        )


class ListTests(CommandCase):
    def test_listing_is_read_only_and_names_states_and_commands(self):
        self.write("novo", source([], self.root / "x"))
        for text in ("listar plugins", "Jarvis, liste os plugins.", "meus plugins", "quais plugins tenho"):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "query", text)
            self.assertIn("• teste — aprovado; comandos: eco, soma", outcome["message"])
            self.assertIn("• novo — não aprovado", outcome["message"])
            self.assertNotIn("usar a rede", outcome["message"], "a listing shows no permission details")
        self.assertEqual(self.calls, [])

    def test_unavailable_plugins_are_refused_without_effect(self):
        bare = ConversationCommands(self.root, self.registry, None, None, None)
        outcome = bare.prepare("listar plugins")
        self.assertEqual(outcome["routing"], "clarification")
        self.assertIn("Nenhuma ação foi executada", outcome["message"])


class RunTests(CommandCase):
    def test_a_typed_command_becomes_a_review_with_the_exact_arguments(self):
        for text in (
            'executar plugin teste eco texto="olá mundo"', 'Jarvis, rode o plugin TESTE eco texto=oi',
            "usar plugin teste soma a=2 b=3", "execute plugin teste soma a=-4",
        ):
            self.assertTrue(self.commands.recognizes(text), text)
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "proposal", (text, outcome))
            self.commands.discard_all()
            data = outcome["review"]["data"]
            self.assertEqual((data["plugin"], outcome["review"]["capability"], outcome["review"]["action"]), ("teste", "plugins", "call"))
            self.assertIn("EXECUTA o código", data["effect"])
            self.assertEqual(data["permissions"], ["usar a rede"])
        review = self.commands.prepare('executar plugin teste eco texto="olá mundo"')["review"]
        self.assertEqual(review["data"]["arguments"], {"texto": "olá mundo"})
        self.assertEqual(self.commands.prepare("usar plugin teste soma a=2 b=3")["review"]["data"]["arguments"], {"a": 2, "b": 3})
        self.assertEqual(self.calls, [], "preparing never runs anything")

    def test_confirmation_runs_once_through_the_plugin_executor_and_texts_never_confirm(self):
        outcome = self.commands.prepare("executar plugin teste eco texto=oi")
        self.assertIn("não confirma", outcome["message"])
        self.assertEqual(self.commands.prepare("sim")["routing"], "query")
        self.assertEqual(self.calls, [])
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.DISPATCHED, receipt.message)
        self.assertEqual(self.calls, [("teste", "eco", {"texto": "oi"})])
        self.assertEqual(self.catalog.status()["results"][0]["output"], "feito")
        self.assertEqual(self.apply(outcome).state, EffectState.FAILED)
        self.assertEqual(len(self.calls), 1)

    def test_bad_requests_are_clarifications_and_never_reach_the_runner(self):
        for text in (
            "executar plugin nao_existe eco texto=oi",
            "executar plugin teste inexistente",
            "executar plugin teste eco",
            "executar plugin teste eco texto=a texto=b",
            "executar plugin teste eco outro=1",
            "executar plugin teste soma a=1.5",
            "executar plugin teste soma a=abc",
            "executar plugin teste soma a=sim",
            'executar plugin teste eco texto="' + "x" * 2001 + '"',
        ):
            outcome = self.commands.prepare(text)
            self.assertEqual(outcome["routing"], "clarification", text)
            self.assertIn("Nenhuma ação foi executada", outcome["message"], text)
        self.write("solto", source([], self.root / "x"))
        self.assertEqual(self.commands.prepare("executar plugin solto eco texto=a")["routing"], "clarification")
        self.assertEqual(self.calls, [])

    def test_look_alikes_and_negations_are_not_commands(self):
        for text in (
            "como executar plugin teste eco", "executar o plugin", "executar plugin teste", "plugins",
            "executar plugin teste eco; rm -rf", "executar plugin teste eco texto=a && x",
        ):
            outcome = self.commands.prepare(text)
            self.assertNotEqual(outcome["routing"], "proposal", text)
        self.assertEqual(self.commands.prepare("não execute plugin teste eco texto=a")["routing"], "query")
        self.assertEqual(self.calls, [])

    def test_a_revoked_plugin_cannot_run_even_with_a_pending_conversation_review(self):
        outcome = self.commands.prepare("executar plugin teste eco texto=oi")
        self.confirm(self.review("revoke", "teste"), "revoke")
        receipt = self.apply(outcome)
        self.assertEqual(receipt.state, EffectState.FAILED)
        self.assertEqual(self.calls, [])

    def test_discarding_the_conversation_review_releases_the_catalog_review(self):
        for _ in range(3):
            self.commands.prepare("executar plugin teste eco texto=oi")
        self.assertEqual(self.commands.prepare("executar plugin teste eco texto=oi")["routing"], "clarification")
        self.commands.discard_all()
        self.assertEqual(self.commands.prepare("executar plugin teste eco texto=oi")["routing"], "proposal")

    def test_help_mentions_plugins_and_scheduled_plans_stay_reminders(self):
        self.assertIn("executar plugin nome comando chave=valor", self.commands.prepare("ajuda comandos")["message"])
        outcome = self.commands.prepare("agende toda segunda às 09:00 executar plugin teste eco texto=oi")
        self.assertIn(outcome["routing"], {"proposal", "clarification", "query"})
        self.assertEqual(self.calls, [], "a plan never runs a plugin")
