# rough lunge: OpenPose-style stick figure with a rigid staff, from three poses (coordinates read off the Qwen keys at 640x960)
import cv2,numpy as np,sys,os,math
out=sys.argv[1]; os.makedirs(out,exist_ok=True)
names="nose neck rs re rw ls le lw rh rk ra lh lk la".split()
#            nose      neck      rs(scr-L)  re        rw        ls(scr-R)  le        lw        rh        rk        ra        lh        lk        la
A=np.array([(306,188),(314,219),(250,262),(185,206),(175,94),(366,256),(429,206),(450,94),(266,437),(235,600),(210,737),(366,437),(410,612),(422,750)],float)
# chamber: staff drawn back at chest height on the way down, weight shifting
M=np.array([(298,232),(296,262),(244,290),(250,392),(330,418),(340,290),(408,350),(404,420),(262,462),(205,600),(135,740),(330,458),(420,590),(418,735)],float)
B=np.array([(310,256),(282,290),(258,312),(357,350),(451,356),(301,319),(389,328),(476,347),(264,475),(158,588),(51,781),(307,469),(439,550),(401,712)],float)
stA=((31,69),(607,71)); stM=((150,448),(700,392)); stB=((358,331),(700,392))
bones=[("neck","rs",(255,0,0)),("neck","ls",(255,85,0)),("rs","re",(255,170,0)),("re","rw",(255,255,0)),("ls","le",(170,255,0)),("le","lw",(85,255,0)),
 ("neck","rh",(0,255,0)),("rh","rk",(0,255,85)),("rk","ra",(0,255,170)),("neck","lh",(0,255,255)),("lh","lk",(0,170,255)),("lk","la",(0,85,255)),("neck","nose",(0,0,255))]
ix={n:i for i,n in enumerate(names)}
def ease(t): return t*t*(3-2*t)
N=49
for f in range(N):
    t=f/(N-1)
    if t<.5: u=ease(t/.5); J=A*(1-u)+M*u; s0=np.array(stA[0])*(1-u)+np.array(stM[0])*u; s1=np.array(stA[1])*(1-u)+np.array(stM[1])*u
    else: u=ease((t-.5)/.5); J=M*(1-u)+B*u; s0=np.array(stM[0])*(1-u)+np.array(stB[0])*u; s1=np.array(stM[1])*(1-u)+np.array(stB[1])*u
    im=np.zeros((960,640,3),np.uint8)
    cv2.line(im,tuple(np.int32(s0)),tuple(np.int32(s1)),(70,120,180),9,cv2.LINE_AA)   # the staff, one straight stroke
    for a,b,c in bones: cv2.line(im,tuple(np.int32(J[ix[a]])),tuple(np.int32(J[ix[b]])),c[::-1],8,cv2.LINE_AA)
    for p in J: cv2.circle(im,tuple(np.int32(p)),6,(255,255,255),-1,cv2.LINE_AA)
    cv2.imwrite(f"{out}/{f:05d}.png",im)
