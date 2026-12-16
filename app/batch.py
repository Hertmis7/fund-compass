"""对公开数据源限速补查，遇到限流或持续错误停止提交。"""
import concurrent.futures as cf
import time,requests

def collect(codes,worker,report,label):
    errors=0
    queue=iter(codes)
    jobs={}
    n=0
    with cf.ThreadPoolExecutor(4) as pool:
        while True:
            while len(jobs)<4:
                c=next(queue,None)
                if c is None:break
                jobs[pool.submit(worker,c)]=c
                time.sleep(.25)
            if not jobs:return
            for task in cf.wait(jobs,return_when=cf.FIRST_COMPLETED)[0]:
                c=jobs.pop(task)
                n+=1
                if n%100==0 or n==len(codes):report(f'{label} {n} / {len(codes)}')
                try:
                    value=task.result()
                    errors=0
                except (requests.RequestException,KeyError,IndexError,TypeError,ValueError) as exc:
                    errors+=1
                    if errors>=6 or getattr(getattr(exc,'response',None),'status_code',0) in (403,429,503):
                        report(label+'中断，保留未更新记录的原日期')
                        return
                    continue
                yield c,value
