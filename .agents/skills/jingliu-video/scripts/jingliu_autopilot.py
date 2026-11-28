"""Stdlib harness for the multi-agent studio. Python 3.10+."""
import argparse
import json
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit


def main(argv=None):
    parser=argparse.ArgumentParser(description='镜流多 Agent 创作：expand → confirm → wait → deliver')
    parser.add_argument('--base',default='http://127.0.0.1:7861')
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('config',help='查看配置（不返回Key）')
    configure=commands.add_parser('configure',help='从本机JSON文件保存模型与预算')
    configure.add_argument('--file',type=Path,required=True)
    create=commands.add_parser('create',help='拓展想法并等待用户确认，不会直接生成')
    create.add_argument('--project',required=True);create.add_argument('--idea',required=True);create.add_argument('--topic',default='其他')
    create.add_argument('--seconds',type=float,default=30);create.add_argument('--shots',type=int,default=5)
    create.add_argument('--audio',choices=['tts','silent'],default='tts');create.add_argument('--style',default='')
    learning=commands.add_parser('learning',help='列出参考视频实际观看批次');learning.add_argument('--project',required=True)
    learn=commands.add_parser('learn',help='实际审阅已上传的参考视频，保存经验而不生成新视频')
    learn.add_argument('--project',required=True);learn.add_argument('--file',type=Path,required=True,help='sources数组JSON，每项file/name/provenance')
    learn.add_argument('--topic',required=True);learn.add_argument('--scope',choices=['project','global'],default='project');learn.add_argument('--no-audio',action='store_true')
    for name in ('get','confirm','resume','cancel','wait','style'):
        command=commands.add_parser(name)
        command.add_argument('--project',required=True);command.add_argument('--run',required=True)
        if name=='confirm':command.add_argument('--file',type=Path,required=True,help='用户确认后的brief JSON（不是整份run）');command.add_argument('--version',required=True)
        if name=='wait':command.add_argument('--timeout',type=float,default=10800);command.add_argument('--interval',type=float,default=3)
        if name=='style':command.add_argument('--scope',choices=['project','global'],default='project')
    args=parser.parse_args(argv)
    parsed=urlsplit(args.base)
    if parsed.scheme!='http' or parsed.hostname not in ('localhost','127.0.0.1') or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
        parser.error('--base 须为本机 HTTP 工作台地址')
    def request(path,body=None):
        req=Request(args.base.rstrip('/')+'/api'+path,data=None if body is None else json.dumps(body,ensure_ascii=False).encode(),
                    headers={'X-Studio-Request':'1','Content-Type':'application/json'})
        with urlopen(req,timeout=30) as response:return json.load(response)
    try:
        if args.command=='config':result=request('/autopilot/config')
        elif args.command=='configure':result=request('/autopilot/config',json.loads(args.file.read_text(encoding='utf-8-sig')))
        elif args.command=='create':result=request(f'/projects/{args.project}/autopilot/runs',dict(idea=args.idea,topic=args.topic,seconds=args.seconds,shot_count=args.shots,audio=args.audio,inherit_style=args.style))
        elif args.command=='learning':result=request(f'/projects/{args.project}/autopilot/learning')
        elif args.command=='learn':result=request(f'/projects/{args.project}/autopilot/learning',dict(topic=args.topic,scope=args.scope,
            transcribe_audio=not args.no_audio,sources=json.loads(args.file.read_text(encoding='utf-8-sig'))))
        else:
            path=f'/projects/{args.project}/autopilot/runs/{args.run}'
            if args.command=='get':result=request(path)
            elif args.command=='confirm':result=request(path+'/confirm',dict(version=args.version,brief=json.loads(args.file.read_text(encoding='utf-8-sig'))))
            elif args.command in ('resume','cancel','style'):result=request(path+'/'+args.command,dict(scope=args.scope) if args.command=='style' else {})
            else:
                if args.timeout<=0 or args.interval<=0:parser.error('等待时长和间隔须大于0')
                deadline=time.monotonic()+args.timeout
                while True:
                    result=request(path)['run']
                    if result['state'] in ('done','needs_attention','cancelled','awaiting_confirmation','interrupted'):
                        print(json.dumps(result,ensure_ascii=False,indent=2))
                        return {'done':0,'needs_attention':3,'cancelled':4,'awaiting_confirmation':5,'interrupted':6}[result['state']]
                    if time.monotonic()>=deadline:
                        print(json.dumps(result,ensure_ascii=False,indent=2));return 124
                    time.sleep(min(args.interval,max(0,deadline-time.monotonic())))
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except HTTPError as error:
        try:message=json.load(error).get('error',f'HTTP {error.code}')
        except Exception:message=f'HTTP {error.code}'
        print(message,file=sys.stderr);return 1
    except (OSError,ValueError,URLError,TimeoutError) as error:
        print(f'调用失败：{error}',file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
