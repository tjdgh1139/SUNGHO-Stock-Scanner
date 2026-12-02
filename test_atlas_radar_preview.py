import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_atlas_preopen_radar import CLOSES,DATES,OPEN,RUN

class CLI(unittest.TestCase):
    def test_staging_workflow(self):
        app=Path(__file__).with_name("atlas_radar_preview.py")
        with tempfile.TemporaryDirectory() as work:
            files=[Path(work)/'roster.json',Path(work)/'fixture.json']
            roster={"as_of_session":"2026-12-02","source":"sample test",
                    "records":[{"Code":f"{i:06}","Name":str(i),"Market":"KOSPI" if i%2 else "KOSDAQ"}
                               for i in range(1,10)]}
            sample={"days":[d.isoformat() for d in DATES],"as_of":RUN.isoformat(),"opening":OPEN.isoformat(),
                    "bars":{d.isoformat():{r["Code"]:{"close":p,"turnover":6e9 if i==9 else 4e9}
                         for r in roster["records"]} for i,(d,p) in enumerate(zip(DATES,CLOSES))}}
            for f,obj in zip(files,[roster,sample]):
                f.write_text(json.dumps(obj))
            args=[sys.executable,str(app),str(files[0]),"--fixture",str(files[1])]
            report=json.loads(subprocess.check_output(args,text=True))
            self.assertEqual((report["source"],report["observed"],len(report["top"])),("OFFLINE FIXTURE",9,5))
            del sample["bars"][DATES[-1].isoformat()]["000009"]
            files[1].write_text(json.dumps(sample))
            report=json.loads(subprocess.check_output(args,text=True))
            self.assertEqual((report["observed"],report["missing"],report["top"]),(8,["000009"],[]))
