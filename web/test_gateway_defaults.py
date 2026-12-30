import unittest

import llm_ctl


class GatewayDefaultsTest(unittest.TestCase):
    def setUp(self):
        self.model = llm_ctl.DEFAULT_CONFIG["services"][0].copy()
        self.config = {"services": [self.model]}

    def test_qwen4_defaults(self):
        cmd = llm_ctl.build_sglang_command(self.model)
        self.assertEqual(cmd[cmd.index("--context-length") + 1], "1048576")
        yaml = llm_ctl.gen_gateway_yaml(llm_ctl.DEFAULT_CONFIG)
        self.assertEqual(yaml.count("    model_info:"), 1)
        self.assertIn("max_input_tokens: 1048576", yaml)
        self.assertIn("max_output_tokens: 1048576", yaml)
        self.assertIn("supports_reasoning: true", yaml)

    def test_custom_window_and_planner(self):
        self.model["extra_args"] = "--context-length=65536"
        yaml = llm_ctl.gen_gateway_yaml(self.config)
        self.assertIn("max_input_tokens: 65536", yaml)
        self.assertNotIn("supports_reasoning", yaml)
        self.model["extra_args"] = llm_ctl.merge_extra_args(
            self.model["extra_args"], "--context-length 32768")
        self.assertEqual(self.model["extra_args"], "--context-length 32768")
        self.assertIn("max_output_tokens: 32768", llm_ctl.gen_gateway_yaml(self.config))

    def test_no_inferred_window(self):
        self.model["extra_args"] = "--reasoning-parser qwen4"
        self.assertNotIn("max_input_tokens", llm_ctl.gen_gateway_yaml(self.config))
        self.model["model_path"] = "another/model"
        self.assertNotIn("model_info:", llm_ctl.gen_gateway_yaml(self.config))
