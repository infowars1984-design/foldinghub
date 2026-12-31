import sys, os
SRC="PROJECT"; sys.path.insert(0,SRC+"/server/static")
import worker as W
res=[]
def ok(n,c): print(("PASS " if c else "FAIL ")+n); res.append(bool(c))
def atom(i,name,res,ch,num,x,y,z,alt=" "):
    return "ATOM  %5d %-4s%s%3s %s%4d    %8.3f%8.3f%8.3f  1.00 20.00           %s"%(i,name,alt,res,ch,num,x,y,z,name[0])
def residue(start,res,ch,num,x0,names):
    return [atom(start+k,n,res,ch,num,x0+k*0.3,0,0) for k,n in enumerate(names)]
# build a chain of 12 GLY (4 atoms each) with proper C-N spacing, a gap, 3 stray residues, and an incomplete residue
lines=[]; i=1
def gly(num,x):
    global i
    ls=[atom(i,"N","GLY","A",num,x,0,0),atom(i+1,"CA","GLY","A",num,x+1.4,0,0,alt="A"),atom(i+2,"C","GLY","A",num,x+2.5,0,0),atom(i+3,"O","GLY","A",num,x+2.9,1,0)]
    i+=4; return ls
for n in range(1,13): lines+=gly(n,n*3.8)           # contiguous: C(n) to N(n+1) is 1.3 A apart
for n in range(13,15): lines+=gly(n,200+n*3.8)      # a floating piece of 2 residues, far away
lines.append(atom(i,"N","SER","A",15,300,0,0)); i+=1  # a Ser with only one atom: incomplete
out=W.add_chain_breaks("\n".join(lines))
ok("alternate-location letters are blanked", all(l[16]==" " for l in out.splitlines() if l.startswith("ATOM")))
ok("the 12-residue segment is kept", sum(1 for l in out.splitlines() if l.startswith("ATOM") and l[22:26].strip() in {str(n) for n in range(1,13)})==48)
ok("tiny floating pieces and incomplete residues are dropped", not any(l[22:26].strip() in ("13","14","15") for l in out.splitlines() if l.startswith("ATOM")))
ok("ends with TER", out.strip().splitlines()[-1]=="TER")
# a real break: residues 1-9 then 20-30
lines=[]; i=1
for n in list(range(1,10))+list(range(20,31)): lines+=gly(n,(n if n<10 else n+8)*3.8)
out=W.add_chain_breaks("\n".join(lines)); L=out.splitlines()
t=[k for k,l in enumerate(L) if l=="TER"]
ok("a TER is placed at the gap", len(t)==2 and L[t[0]-1][22:26].strip()=="9" and L[t[0]+1][22:26].strip()=="20")
ok("no break inside a continuous chain", W.add_chain_breaks("\n".join(l for l in lines if int(l[22:26])<10)).count("TER")==1)
print(sum(res),"/",len(res)); sys.exit(0 if all(res) else 1)
