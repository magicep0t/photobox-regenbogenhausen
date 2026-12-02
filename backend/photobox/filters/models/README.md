# Models for the photo filters

| File | What | Source | License |
|---|---|---|---|
| `face_detection_yunet_2023mar_dynamic.onnx` | YuNet face detector (in git) | [opencv/face_detection_yunet](https://huggingface.co/opencv/face_detection_yunet), `face_detection_yunet_2023mar.onnx`; changed: input height and width are free instead of fixed to 640 × 640, weights untouched | MIT |
| `movenet_multipose_lightning.onnx` | MoveNet MultiPose Lightning, up to 6 bodies with 17 joints (19 MB, not in git) | [Xenova/movenet-multipose-lightning](https://huggingface.co/Xenova/movenet-multipose-lightning), `onnx/model.onnx`, originally by Google | Apache 2.0 |

`bash deploy/get-models.sh` downloads the second one and checks it
(`deploy/deploy.sh` does this by itself).
