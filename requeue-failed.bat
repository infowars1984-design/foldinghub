@echo off
rem Puts the failed test job(s) back in the queue. Run on the server PC while the server is running.
cd /d "%~dp0"
for /f "usebackq tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
echo Requeueing failed jobs...
.venv\Scripts\python.exe -c "import os,json,urllib.request as u;t=os.environ['ADMIN_TOKEN'];b='http://localhost:8000';g=lambda p,d=None:json.load(u.urlopen(u.Request(b+p,data=d,headers={'x-admin-token':t,'content-type':'application/json'})));ids=[j['id'] for j in json.load(u.urlopen(b+'/api/jobs?status=failed&limit=200'))['jobs']];print('failed jobs:',ids);print(g('/api/admin/requeue',json.dumps({'ids':ids}).encode()) if ids else 'nothing to do')" > requeue-result.txt 2>&1
type requeue-result.txt
timeout /t 4 >nul
