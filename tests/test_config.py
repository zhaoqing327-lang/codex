"""配置加载与校验。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from chromastudio import config as cfgmod
from chromastudio.config import ConfigError, DEFAULT_CONFIG, load_config, parse_config

ROOT = Path(__file__).resolve().parent.parent


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        os.environ.pop(cfgmod.CONFIG_ENV, None)
        self.addCleanup(env.stop)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, data, name: str = "config.json", *, raw: str | None = None,
              encoding: str = "utf-8") -> Path:
        path = self.dir / name
        path.write_text(raw if raw is not None else json.dumps(data), encoding=encoding)
        return path

    def test_defaults(self) -> None:
        config = parse_config({})
        self.assertEqual(config.comfyui_url, "http://127.0.0.1:8188")
        self.assertEqual((config.app_host, config.app_port), ("127.0.0.1", 7860))
        self.assertEqual(config.models.unet, "Chroma1-HD-Q5_K_M.gguf")
        self.assertEqual(config.models.clip, "t5-v1_1-xxl-encoder-Q5_K_M.gguf")
        self.assertEqual(config.models.clip_type, "chroma")
        self.assertEqual(config.models.vae, "ae.safetensors")
        self.assertEqual(config.defaults.steps, 25)
        self.assertEqual(config.defaults.cfg, 4.0)
        self.assertEqual(config.defaults.sampler_name, "euler")
        self.assertEqual(config.defaults.scheduler, "beta")
        self.assertIn("watermark", config.defaults.negative_prompt)
        self.assertEqual(config.app_url, "http://127.0.0.1:7860")
        self.assertEqual((config.comfyui_host, config.comfyui_port), ("127.0.0.1", 8188))

    def test_example_file_matches_defaults(self) -> None:
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        for key in ("comfyui_url", "app_host", "app_port", "models", "defaults"):
            self.assertEqual(example[key], DEFAULT_CONFIG[key], key)
        for key in ("comfyui_dir", "comfyui_python"):
            self.assertIn(key, example)
        parse_config(example)  # 示例文件本身必须合法

    def test_partial_override_is_merged(self) -> None:
        path = self.write({"app_port": 9000, "models": {"unet": "x.gguf"},
                           "defaults": {"steps": 30}})
        config = load_config(path)
        self.assertEqual(config.app_port, 9000)
        self.assertEqual(config.models.unet, "x.gguf")
        self.assertEqual(config.models.vae, "ae.safetensors")  # 未覆盖的字段保留默认值
        self.assertEqual(config.defaults.steps, 30)
        self.assertEqual(config.defaults.cfg, 4.0)
        self.assertEqual(config.source, path)

    def test_trailing_slash_and_paths(self) -> None:
        config = parse_config({"comfyui_url": "http://localhost:8190/",
                               "comfyui_dir": "  D:/AI/ComfyUI  ",
                               "comfyui_extra_args": ["--lowvram"]})
        self.assertEqual(config.comfyui_url, "http://localhost:8190")
        self.assertEqual(config.comfyui_port, 8190)
        self.assertEqual(config.comfyui_dir, "D:/AI/ComfyUI")
        self.assertEqual(config.comfyui_extra_args, ("--lowvram",))

    def test_listen_all_opens_loopback(self) -> None:
        self.assertEqual(parse_config({"app_host": "0.0.0.0", "app_port": 8000}).app_url,
                         "http://127.0.0.1:8000")

    def test_invalid_values_are_reported_together(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse_config({"comfyui_url": "127.0.0.1:8188", "app_port": 70000,
                          "models": {"unet": ""}, "defaults": {"steps": 0, "cfg": "high"},
                          "comfyui_extra_args": "--lowvram"})
        message = str(ctx.exception)
        for fragment in ("comfyui_url", "app_port", "models.unet", "defaults.steps",
                         "defaults.cfg", "comfyui_extra_args"):
            self.assertIn(fragment, message)

    def test_type_errors(self) -> None:
        with self.assertRaises(ConfigError):
            parse_config({"models": "oops"})
        with self.assertRaises(ConfigError):
            parse_config({"app_port": True})
        with self.assertRaises(ConfigError):
            parse_config([])  # type: ignore[arg-type]
        self.assertEqual(parse_config({"app_port": "7861"}).app_port, 7861)

    def test_json_syntax_error_mentions_location(self) -> None:
        path = self.write(None, raw='{\n  "app_port": 7860\n  "app_host": "127.0.0.1"\n}')
        with self.assertRaises(ConfigError) as ctx:
            load_config(path)
        self.assertIn("第 3 行", str(ctx.exception))

    def test_trailing_comma_hint(self) -> None:
        path = self.write(None, raw='{\n  "app_port": 7860,\n}')
        with self.assertRaises(ConfigError) as ctx:
            load_config(path)
        self.assertIn("逗号", str(ctx.exception))

    def test_windows_backslash_hint(self) -> None:
        path = self.write(None, raw='{"comfyui_dir": "D:\\AI\\ComfyUI"}')
        with self.assertRaises(ConfigError) as ctx:
            load_config(path)
        self.assertIn("双反斜杠", str(ctx.exception))

    def test_utf8_bom_is_accepted(self) -> None:
        path = self.write({"app_port": 7999}, encoding="utf-8-sig")
        self.assertEqual(load_config(path).app_port, 7999)

    def test_missing_explicit_file(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.dir / "nope.json")
        self.assertIn("找不到配置文件", str(ctx.exception))

    def test_env_var_and_fallback_to_defaults(self) -> None:
        path = self.write({"app_port": 7001}, name="custom.json")
        with mock.patch.dict(os.environ, {cfgmod.CONFIG_ENV: str(path)}):
            self.assertEqual(load_config().app_port, 7001)
        with mock.patch.object(cfgmod, "APP_ROOT", self.dir):
            config = load_config(data_dir=self.dir / "data")
            self.assertIsNone(config.source)
            self.assertEqual(config.app_port, 7860)
            self.assertEqual(config.data_dir, self.dir / "data")


class EscapedPathTest(unittest.TestCase):
    def test_json_escape_in_windows_path_is_reported(self) -> None:
        # "C:\new\ComfyUI" 中的 \n 会被 JSON 解析成换行
        with self.assertRaises(ConfigError) as ctx:
            parse_config({"comfyui_dir": "C:\new\\ComfyUI"})
        self.assertIn("正斜杠", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
