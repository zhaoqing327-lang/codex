"""ComfyUI 错误响应的中文翻译。"""

from __future__ import annotations

import unittest

from chromastudio.errors import describe_execution_error, describe_prompt_error


class PromptErrorTest(unittest.TestCase):
    def test_missing_gguf_node_new_format(self) -> None:
        body = {"error": {"type": "missing_node_type",
                          "message": "Node 'UnetLoaderGGUF' not found. The custom node may not be installed.",
                          "extra_info": {"node_id": "1", "class_type": "UnetLoaderGGUF"}},
                "node_errors": {}}
        message = describe_prompt_error(body, 400)
        self.assertIn("UnetLoaderGGUF", message)
        self.assertIn("ComfyUI-GGUF", message)

    def test_missing_node_old_format(self) -> None:
        body = {"error": {"type": "invalid_prompt",
                          "message": "Cannot execute because node CLIPLoaderGGUF does not exist.",
                          "details": "Node ID '#2'", "extra_info": {}}, "node_errors": {}}
        self.assertIn("ComfyUI-GGUF", describe_prompt_error(body, 400))

    def test_missing_model_file(self) -> None:
        body = {
            "error": {"type": "prompt_outputs_failed_validation",
                      "message": "Prompt outputs failed validation", "details": "", "extra_info": {}},
            "node_errors": {"1": {"class_type": "UnetLoaderGGUF", "dependent_outputs": ["9"], "errors": [{
                "type": "value_not_in_list", "message": "Value not in list",
                "details": "unet_name: 'Chroma1-HD-Q5_K_M.gguf' not in ['flux.gguf']",
                "extra_info": {"input_name": "unet_name", "received_value": "Chroma1-HD-Q5_K_M.gguf"}}]}},
        }
        message = describe_prompt_error(body, 400)
        self.assertIn("Chroma1-HD-Q5_K_M.gguf", message)
        self.assertIn("models.unet", message)

    def test_missing_vae_without_extra_info(self) -> None:
        body = {"error": {"message": "Prompt outputs failed validation"},
                "node_errors": {"3": {"class_type": "VAELoader", "errors": [{
                    "type": "value_not_in_list", "message": "Value not in list",
                    "details": "vae_name: 'ae.safetensors' not in []"}]}}}
        message = describe_prompt_error(body, 400)
        self.assertIn("ae.safetensors", message)
        self.assertIn("models.vae", message)

    def test_generic_and_non_json(self) -> None:
        self.assertIn("boom", describe_prompt_error({"error": {"message": "boom"}}, 400))
        self.assertIn("HTTP 500", describe_prompt_error(None, 500))
        self.assertIn("Internal", describe_prompt_error("Internal Server Error", 500))


class ExecutionErrorTest(unittest.TestCase):
    def test_out_of_memory(self) -> None:
        message = describe_execution_error({
            "node_type": "KSampler", "exception_type": "torch.OutOfMemoryError",
            "exception_message": "CUDA out of memory. Tried to allocate 2.00 GiB"})
        self.assertIn("显存不足", message)

    def test_generic(self) -> None:
        message = describe_execution_error({"node_type": "VAEDecode",
                                            "exception_type": "RuntimeError",
                                            "exception_message": "something broke"})
        self.assertIn("VAEDecode", message)
        self.assertIn("something broke", message)
        self.assertIn("ComfyUI", describe_execution_error(None))


if __name__ == "__main__":
    unittest.main()
