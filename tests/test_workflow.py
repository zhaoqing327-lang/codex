"""Prompt JSON 拼装：节点类名、输入连线、ImageScaleToTotalPixels 参数等。"""

from __future__ import annotations

import json
import unittest

from chromastudio import workflow as wf
from chromastudio.config import DEFAULT_CONFIG, parse_config

CONFIG = parse_config({})


def by_class(graph: dict) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for node_id, node in graph.items():
        result.setdefault(node["class_type"], []).append(node_id)
    return result


def single(graph: dict, class_type: str) -> tuple[str, dict]:
    ids = by_class(graph)[class_type]
    assert len(ids) == 1, f"{class_type} 应只有一个，实际 {ids}"
    return ids[0], graph[ids[0]]["inputs"]


class LinkIntegrityMixin:
    def assert_links_valid(self, graph: dict) -> None:
        for node_id, node in graph.items():
            self.assertIn("class_type", node)
            self.assertIsInstance(node["inputs"], dict)
            for name, value in node["inputs"].items():
                if isinstance(value, list):
                    self.assertEqual(len(value), 2, f"{node_id}.{name}")
                    self.assertIsInstance(value[0], str)
                    self.assertIn(value[0], graph, f"{node_id}.{name} 连向不存在的节点")
                    self.assertEqual(value[1], 0)
        json.dumps(graph)  # 必须可以直接序列化为 JSON 发给 /prompt


class Txt2ImgTest(LinkIntegrityMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.graph = wf.build_txt2img("a red fox in the snow", models=CONFIG.models,
                                      defaults=CONFIG.defaults, width=832, height=1216, seed=42)

    def test_node_classes(self) -> None:
        self.assertEqual(
            sorted(by_class(self.graph)),
            sorted(["UnetLoaderGGUF", "CLIPLoaderGGUF", "VAELoader", "CLIPTextEncode",
                    "EmptySD3LatentImage", "KSampler", "VAEDecode", "SaveImage"]),
        )
        self.assertEqual(len(by_class(self.graph)["CLIPTextEncode"]), 2)
        self.assertNotIn("LoadImage", by_class(self.graph))
        self.assertNotIn("ImageScaleToTotalPixels", by_class(self.graph))
        self.assertNotIn("VAEEncode", by_class(self.graph))

    def test_loaders_use_configured_models(self) -> None:
        unet_id, unet = single(self.graph, "UnetLoaderGGUF")
        self.assertEqual(unet, {"unet_name": "Chroma1-HD-Q5_K_M.gguf"})
        clip_id, clip = single(self.graph, "CLIPLoaderGGUF")
        self.assertEqual(clip, {"clip_name": "t5-v1_1-xxl-encoder-Q5_K_M.gguf", "type": "chroma"})
        vae_id, vae = single(self.graph, "VAELoader")
        self.assertEqual(vae, {"vae_name": "ae.safetensors"})

    def test_text_encoders(self) -> None:
        sampler_id, sampler = single(self.graph, "KSampler")
        positive = self.graph[sampler["positive"][0]]
        negative = self.graph[sampler["negative"][0]]
        self.assertEqual(positive["class_type"], "CLIPTextEncode")
        self.assertEqual(negative["class_type"], "CLIPTextEncode")
        self.assertEqual(positive["inputs"]["text"], "a red fox in the snow")
        self.assertEqual(negative["inputs"]["text"], DEFAULT_CONFIG["defaults"]["negative_prompt"])
        clip_id, _ = single(self.graph, "CLIPLoaderGGUF")
        self.assertEqual(positive["inputs"]["clip"], [clip_id, 0])
        self.assertEqual(negative["inputs"]["clip"], [clip_id, 0])

    def test_latent_and_sampler(self) -> None:
        latent_id, latent = single(self.graph, "EmptySD3LatentImage")
        self.assertEqual(latent, {"width": 832, "height": 1216, "batch_size": 1})
        _, sampler = single(self.graph, "KSampler")
        unet_id, _ = single(self.graph, "UnetLoaderGGUF")
        self.assertEqual(sampler["model"], [unet_id, 0])
        self.assertEqual(sampler["latent_image"], [latent_id, 0])
        self.assertEqual(sampler["seed"], 42)
        self.assertEqual(sampler["steps"], 25)
        self.assertEqual(sampler["cfg"], 4.0)
        self.assertEqual(sampler["sampler_name"], "euler")
        self.assertEqual(sampler["scheduler"], "beta")
        self.assertEqual(sampler["denoise"], 1.0)

    def test_decode_and_save(self) -> None:
        sampler_id, _ = single(self.graph, "KSampler")
        vae_id, _ = single(self.graph, "VAELoader")
        decode_id, decode = single(self.graph, "VAEDecode")
        self.assertEqual(decode, {"samples": [sampler_id, 0], "vae": [vae_id, 0]})
        _, save = single(self.graph, "SaveImage")
        self.assertEqual(save, {"filename_prefix": "ChromaStudio", "images": [decode_id, 0]})

    def test_links_and_json(self) -> None:
        self.assert_links_valid(self.graph)

    def test_random_seed_when_omitted(self) -> None:
        seeds = {
            single(wf.build_txt2img("x", models=CONFIG.models, defaults=CONFIG.defaults,
                                    width=1024, height=1024), "KSampler")[1]["seed"]
            for _ in range(5)
        }
        self.assertGreater(len(seeds), 1)
        for seed in seeds:
            self.assertTrue(0 <= seed <= wf.MAX_SEED)


class Img2ImgTest(LinkIntegrityMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.graph = wf.build_img2img("make it autumn", image_name="ref_abc.png", denoise=0.5,
                                      models=CONFIG.models, defaults=CONFIG.defaults, seed=7)

    def test_node_classes(self) -> None:
        classes = by_class(self.graph)
        self.assertEqual(
            sorted(classes),
            sorted(["UnetLoaderGGUF", "CLIPLoaderGGUF", "VAELoader", "CLIPTextEncode", "LoadImage",
                    "ImageScaleToTotalPixels", "VAEEncode", "KSampler", "VAEDecode", "SaveImage"]),
        )
        self.assertNotIn("EmptySD3LatentImage", classes)

    def test_reference_chain(self) -> None:
        load_id, load = single(self.graph, "LoadImage")
        self.assertEqual(load, {"image": "ref_abc.png"})
        scale_id, scale = single(self.graph, "ImageScaleToTotalPixels")
        self.assertEqual(scale, {
            "upscale_method": "lanczos",
            "megapixels": 1.0,
            "resolution_steps": 16,
            "image": [load_id, 0],
        })
        encode_id, encode = single(self.graph, "VAEEncode")
        vae_id, _ = single(self.graph, "VAELoader")
        self.assertEqual(encode, {"pixels": [scale_id, 0], "vae": [vae_id, 0]})
        _, sampler = single(self.graph, "KSampler")
        self.assertEqual(sampler["latent_image"], [encode_id, 0])

    def test_denoise_from_slider(self) -> None:
        _, sampler = single(self.graph, "KSampler")
        self.assertEqual(sampler["denoise"], 0.5)
        self.assertEqual(sampler["steps"], 25)
        self.assertEqual(sampler["seed"], 7)

    def test_denoise_is_clamped(self) -> None:
        for given, expected in ((0.05, 0.35), (2, 0.90), (0.65, 0.65)):
            graph = wf.build_img2img("x", image_name="a.png", denoise=given,
                                     models=CONFIG.models, defaults=CONFIG.defaults, seed=1)
            self.assertEqual(single(graph, "KSampler")[1]["denoise"], expected)

    def test_links_and_json(self) -> None:
        self.assert_links_valid(self.graph)

    def test_requires_image_name(self) -> None:
        with self.assertRaises(ValueError):
            wf.build_img2img("x", image_name="", denoise=0.6, models=CONFIG.models,
                             defaults=CONFIG.defaults)


class OptionsTest(unittest.TestCase):
    def test_aspect_presets(self) -> None:
        self.assertEqual([(p.key, p.width, p.height) for p in wf.ASPECT_PRESETS.values()],
                         [("1:1", 1024, 1024), ("2:3", 832, 1216), ("3:2", 1216, 832)])
        self.assertEqual(wf.get_aspect(None).key, "1:1")
        self.assertEqual(wf.get_aspect(" 3:2 ").width, 1216)
        with self.assertRaises(ValueError):
            wf.get_aspect("16:9")

    def test_clamp_denoise(self) -> None:
        self.assertEqual(wf.clamp_denoise(None), 0.65)
        self.assertEqual(wf.clamp_denoise(""), 0.65)
        self.assertEqual(wf.clamp_denoise("0.7"), 0.7)
        self.assertEqual(wf.clamp_denoise(0.1), 0.35)
        self.assertEqual(wf.clamp_denoise(5), 0.9)
        for bad in ("abc", float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                wf.clamp_denoise(bad)

    def test_custom_defaults_flow_into_graph(self) -> None:
        cfg = parse_config({"defaults": {"steps": 30, "cfg": 3.5, "sampler_name": "dpmpp_2m",
                                         "scheduler": "simple", "negative_prompt": "ugly"},
                            "models": {"unet": "other.gguf"}})
        graph = wf.build_txt2img("x", models=cfg.models, defaults=cfg.defaults, width=1024,
                                 height=1024, seed=1)
        sampler = single(graph, "KSampler")[1]
        self.assertEqual((sampler["steps"], sampler["cfg"], sampler["sampler_name"],
                          sampler["scheduler"]), (30, 3.5, "dpmpp_2m", "simple"))
        self.assertEqual(single(graph, "UnetLoaderGGUF")[1]["unet_name"], "other.gguf")
        negative = graph[sampler["negative"][0]]["inputs"]["text"]
        self.assertEqual(negative, "ugly")


class ProgressMappingTest(unittest.TestCase):
    def test_sampling_percent(self) -> None:
        self.assertEqual(wf.sampling_percent(0, 25), wf.STAGE_SAMPLING.start)
        self.assertEqual(wf.sampling_percent(25, 25), wf.STAGE_SAMPLING.end)
        mid = wf.sampling_percent(12.5, 25)
        self.assertAlmostEqual(mid, (wf.STAGE_SAMPLING.start + wf.STAGE_SAMPLING.end) / 2)
        self.assertEqual(wf.sampling_percent("x", 25), wf.STAGE_SAMPLING.start)
        self.assertEqual(wf.sampling_percent(3, 0), wf.STAGE_SAMPLING.start)

    def test_every_node_has_a_stage(self) -> None:
        for graph in (
            wf.build_txt2img("x", models=CONFIG.models, defaults=CONFIG.defaults, width=1024,
                             height=1024, seed=1),
            wf.build_img2img("x", image_name="a.png", denoise=0.6, models=CONFIG.models,
                             defaults=CONFIG.defaults, seed=1),
        ):
            for node_id in graph:
                self.assertIsNotNone(wf.stage_for_node(node_id), node_id)
        self.assertIsNone(wf.stage_for_node(None))
        self.assertIsNone(wf.stage_for_node("999"))

    def test_find_output_images(self) -> None:
        outputs = {
            "3": {"images": [{"filename": "temp.png", "subfolder": "", "type": "temp"}]},
            wf.SAVE: {"images": [{"filename": "ChromaStudio_00001_.png", "subfolder": "",
                                  "type": "output"}]},
        }
        found = wf.find_output_images(outputs)
        self.assertEqual([i["filename"] for i in found], ["ChromaStudio_00001_.png"])
        self.assertEqual(wf.find_output_images(None), [])
        self.assertEqual(wf.find_output_images({"x": {"images": [{"type": "temp", "filename": "a"}]}}), [])


if __name__ == "__main__":
    unittest.main()
