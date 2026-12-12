"""Optional lightweight native 2D reference renderer, using existing local checkpoints.

No downloads, network services or weight installation. This graph is intended
for conventional SD1.x checkpoints with embedded CLIP and VAE (not FLUX/SDXL).
"""
import os


def configured_checkpoint():
    return os.environ.get('JINGLIU_IMAGE_CHECKPOINT', '').strip()


def graph_for(*, checkpoint, prompt, aspect, seed, job_id, reference=None):
    if not checkpoint or not prompt:
        raise ValueError('图像模型和提示词不能为空')
    width, height = (448, 800) if aspect == '9:16' else (800, 448)
    graph = {
        '31': {'class_type':'CheckpointLoaderSimple','inputs':{'ckpt_name':checkpoint}},
        '32': {'class_type':'CLIPTextEncode','inputs':{'text':prompt,'clip':['31',1]}},
        '33': {'class_type':'CLIPTextEncode','inputs':{'text':'blurry, distorted, low quality, watermark, text','clip':['31',1]}},
        '36': {'class_type':'KSampler','inputs':{
            'model':['31',0],'seed':seed,'steps':16,'cfg':6.0,
            'sampler_name':'euler','scheduler':'normal','positive':['32',0],
            'negative':['33',0],'latent_image':['34',0],'denoise':1.0}},
        '37': {'class_type':'VAEDecode','inputs':{'samples':['36',0],'vae':['31',2]}},
        '38': {'class_type':'SaveImage','inputs':{'images':['37',0],
            'filename_prefix':f'image/drama_studio/{job_id}/reference'}},
    }
    if reference:
        graph.update({
            '34': {'class_type':'VAEEncode','inputs':{'pixels':['40',0],'vae':['31',2]}},
            '39': {'class_type':'LoadImage','inputs':{'image':reference}},
            '40': {'class_type':'ImageScale','inputs':{'image':['39',0],'width':width,
                'height':height,'upscale_method':'bicubic','crop':'center'}},
        })
        graph['36']['inputs']['denoise'] = .55
    else:
        graph['34'] = {'class_type':'EmptyLatentImage','inputs':{'width':width,'height':height,'batch_size':1}}
    return graph, dict(width=width,height=height,steps=16,frames=1,seed=seed)


def validate_checkpoint(schema, checkpoint):
    options = schema.get('CheckpointLoaderSimple', {}).get('input', {}).get('required', {}).get('ckpt_name', [])
    if not options or not isinstance(options[0], list) or checkpoint not in options[0]:
        raise RuntimeError('已配置独立图片模型，但 ComfyUI 未发现该 checkpoint；请检查本地模型文件和配置。不会自动改用 H3。')
