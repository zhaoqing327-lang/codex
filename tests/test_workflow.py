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
        self.assertEqual(sampler["steps"], 28)
        self.assertEqual(sampler["cfg"], 3.5)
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
        self.assertEqual(sampler["steps"], 28)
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


class InpaintTest(LinkIntegrityMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.graph = wf.build_inpaint("a full moon", image_name="ref.png", mask_name="mask.png",
                                      denoise=0.85, models=CONFIG.models, defaults=CONFIG.defaults,
                                      seed=9)

    def test_node_classes(self) -> None:
        classes = by_class(self.graph)
        self.assertEqual(sorted(classes), sorted([
            "UnetLoaderGGUF", "CLIPLoaderGGUF", "VAELoader", "CLIPTextEncode", "LoadImage",
            "ImageScaleToTotalPixels", "VAEEncode", "ImageToMask", "SetLatentNoiseMask",
            "KSampler", "VAEDecode", "ImageCompositeMasked", "SaveImage"]))
        self.assertEqual(len(classes["LoadImage"]), 2)
        self.assertEqual(len(classes["ImageScaleToTotalPixels"]), 2)

    def test_mask_is_scaled_exactly_like_the_image(self) -> None:
        image_scale = self.graph[wf.SCALE]["inputs"]
        mask_scale = self.graph[wf.MASK_SCALE]["inputs"]
        self.assertEqual(self.graph[wf.LOAD_IMAGE]["inputs"], {"image": "ref.png"})
        self.assertEqual(self.graph[wf.MASK_LOAD]["inputs"], {"image": "mask.png"})
        self.assertEqual(image_scale["image"], [wf.LOAD_IMAGE, 0])
        self.assertEqual(mask_scale["image"], [wf.MASK_LOAD, 0])
        self.assertEqual((image_scale["upscale_method"], image_scale["megapixels"],
                          image_scale["resolution_steps"]), ("lanczos", 1.0, 16))
        # 同样的总像素与步长 → 同样的输出尺寸；最近邻保证遮罩边界不被插值
        self.assertEqual((mask_scale["upscale_method"], mask_scale["megapixels"],
                          mask_scale["resolution_steps"]), ("nearest-exact", 1.0, 16))
        self.assertEqual(self.graph[wf.MASK_CONVERT],
                         {"class_type": "ImageToMask",
                          "inputs": {"image": [wf.MASK_SCALE, 0], "channel": "red"}})

    def test_latent_noise_mask_into_sampler(self) -> None:
        encode = self.graph[wf.ENCODE]["inputs"]
        self.assertEqual(encode["pixels"], [wf.SCALE, 0])
        noise = self.graph[wf.NOISE_MASK]["inputs"]
        self.assertEqual(noise, {"samples": [wf.ENCODE, 0], "mask": [wf.MASK_CONVERT, 0]})
        sampler = self.graph[wf.SAMPLER]["inputs"]
        self.assertEqual(sampler["latent_image"], [wf.NOISE_MASK, 0])
        self.assertEqual((sampler["denoise"], sampler["seed"], sampler["steps"]), (0.85, 9, 28))

    def test_unpainted_pixels_come_from_the_original(self) -> None:
        composite = self.graph[wf.COMPOSITE]
        self.assertEqual(composite["class_type"], "ImageCompositeMasked")
        self.assertEqual(composite["inputs"], {
            "destination": [wf.SCALE, 0], "source": [wf.DECODE, 0], "x": 0, "y": 0,
            "resize_source": False, "mask": [wf.MASK_CONVERT, 0]})
        self.assertEqual(self.graph[wf.SAVE]["inputs"]["images"], [wf.COMPOSITE, 0])

    def test_denoise_clamped_to_inpaint_range(self) -> None:
        for given, expected in ((0.1, 0.5), (3, 1.0), (0.7, 0.7)):
            graph = wf.build_inpaint("x", image_name="a.png", mask_name="m.png", denoise=given,
                                     models=CONFIG.models, defaults=CONFIG.defaults, seed=1)
            self.assertEqual(graph[wf.SAMPLER]["inputs"]["denoise"], expected)

    def test_links_and_json(self) -> None:
        self.assert_links_valid(self.graph)

    def test_requires_names(self) -> None:
        for image, mask in (("", "m.png"), ("a.png", "")):
            with self.assertRaises(ValueError):
                wf.build_inpaint("x", image_name=image, mask_name=mask, denoise=0.9,
                                 models=CONFIG.models, defaults=CONFIG.defaults)


class StageLabelTest(unittest.TestCase):
    def test_rewrite_stages_fit_in_share(self) -> None:
        stages = (wf.STAGE_FREE_VRAM, wf.STAGE_VLM_START, wf.STAGE_VLM_THINK,
                  wf.STAGE_VLM_THINK_IMAGE, wf.STAGE_VLM_STOP)
        for stage in stages:
            self.assertLessEqual(stage.end, wf.REWRITE_SHARE)
            self.assertLessEqual(stage.start, stage.end)
        self.assertEqual(wf.STAGE_VLM_STOP.end, wf.REWRITE_SHARE)
        labels = [s.label for s in stages] + [wf.STAGE_WAIT_ENGINE.label]
        for label in labels:  # 阶段文案只用中文描述，不出现技术名词
            self.assertFalse(any(ch.isascii() and ch.isalpha() for ch in label), label)


class OptionsTest(unittest.TestCase):
    def test_aspect_presets(self) -> None:
        self.assertEqual([(p.key, p.width, p.height) for p in wf.ASPECT_PRESETS.values()],
                         [("1:1", 1024, 1024), ("3:4", 896, 1152), ("2:3", 832, 1216),
                          ("9:16", 768, 1344), ("4:3", 1152, 896), ("3:2", 1216, 832),
                          ("16:9", 1344, 768)])
        for preset in wf.ASPECT_PRESETS.values():
            # 约 1MP、边长为 16 的倍数，且比例与名称相符
            self.assertEqual((preset.width % 16, preset.height % 16), (0, 0))
            self.assertLess(abs(preset.width * preset.height / 1024 ** 2 - 1), 0.04)
            a, b = (int(v) for v in preset.key.split(":"))
            self.assertLess(abs(preset.width / preset.height / (a / b) - 1), 0.04)
            self.assertIn(preset.key, preset.label)
        self.assertEqual(wf.get_aspect(None).key, "1:1")
        self.assertEqual(wf.get_aspect(" 3:2 ").width, 1216)
        with self.assertRaises(ValueError):
            wf.get_aspect("21:9")

    def test_style_presets(self) -> None:
        self.assertEqual(list(wf.STYLE_PRESETS),
                         ["none", "photo", "cinematic", "anime", "watercolor", "oil", "ink",
                          "render3d", "sketch"])
        self.assertEqual(wf.get_style(None).key, "none")
        self.assertEqual(wf.get_style("").key, "none")
        with self.assertRaises(ValueError):
            wf.get_style("vaporwave")
        for preset in wf.STYLE_PRESETS.values():
            self.assertTrue(preset.label)
            self.assertRegex(preset.swatch, r"^#[0-9a-f]{6}$")
            self.assertEqual(set(preset.to_dict()), {"key", "label", "swatch"})  # 后缀不下发前端
            if preset.key != "none":
                self.assertTrue(preset.suffix.isascii() and preset.suffix)

    def test_compose_prompt(self) -> None:
        self.assertEqual(wf.compose_prompt("a fox", "none"), "a fox")
        self.assertEqual(wf.compose_prompt("a fox", None), "a fox")
        suffix = wf.STYLE_PRESETS["ink"].suffix
        self.assertEqual(wf.compose_prompt("a fox", "ink"), f"a fox, {suffix}")
        self.assertEqual(wf.compose_prompt("a fox.  ", "ink"), f"a fox, {suffix}")
        self.assertEqual(wf.compose_prompt("", "ink"), suffix)

    def test_scaled_size_matches_comfyui(self) -> None:
        from tests.fake_comfyui import comfy_scaled_size
        for w, h in ((48, 32), (300, 200), (1200, 800), (4032, 3024), (100, 160), (1024, 1024),
                     (777, 333)):
            self.assertEqual(wf.scaled_size(w, h), comfy_scaled_size(w, h, 1.0, 16), (w, h))
        self.assertEqual(wf.scaled_size(1024, 1024), (1024, 1024))

    def test_clamp_denoise_inpaint_range(self) -> None:
        self.assertEqual(wf.clamp_denoise(None, "inpaint"), 0.9)
        self.assertEqual(wf.clamp_denoise(0.2, "inpaint"), 0.5)
        self.assertEqual(wf.clamp_denoise(1.5, "inpaint"), 1.0)
        self.assertEqual(wf.clamp_denoise("0.75", "inpaint"), 0.75)
        self.assertEqual(wf.DENOISE_RANGES["inpaint"], (0.5, 1.0, 0.9))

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
            wf.build_inpaint("x", image_name="a.png", mask_name="m.png", denoise=0.9,
                             models=CONFIG.models, defaults=CONFIG.defaults, seed=1),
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
