"""Gera o diagrama da Fase 3 (docs/arquitetura/) em .drawio e .svg.

Rodar da raiz do projeto: uv run python docs/arquitetura/gerar_diagrama.py
"""
import html
from xml.sax.saxutils import escape

W, H = 1500, 960
# kind: group styles
GROUPS = [
 # id, label, x,y,w,h, stroke, fill, dashed, grIcon
 ("cloud","AWS Cloud (conta copiloto)",150,20,1190,900,"#232F3E","none",False,"mxgraph.aws4.group_aws_cloud_alt"),
 ("region","Região us-east-1",170,60,1150,840,"#00A4A6","none",True,"mxgraph.aws4.group_region"),
 ("vpc","VPC copiloto: 2 AZs, sem NAT Gateway",330,100,570,560,"#8C4FFF","none",False,"mxgraph.aws4.group_vpc2"),
 ("aza","us-east-1a",345,140,265,505,"#147EBA","none",True,None),
 ("azb","us-east-1b",620,140,265,505,"#147EBA","none",True,None),
 ("puba","Subnet pública",358,172,240,175,"#7AA116","#F2F6E8",False,"mxgraph.aws4.group_public_subnet"),
 ("pubb","Subnet pública",633,172,240,175,"#7AA116","#F2F6E8",False,"mxgraph.aws4.group_public_subnet"),
 ("isoa","Subnet isolada (sem internet)",358,365,240,265,"#00A4A6","#E6F6F7",False,"mxgraph.aws4.group_private_subnet"),
 ("isob","Subnet isolada (sem internet)",633,365,240,265,"#00A4A6","#E6F6F7",False,"mxgraph.aws4.group_private_subnet"),
]
C = dict(compute="#ED7100", storage="#7AA116", db="#C925D1", integ="#E7157B", net="#8C4FFF",
         mgmt="#E7157B", sec="#DD344C", ml="#01A88D", ext="#232F3E")
S = 56
NODES = [
 # id, label, x,y, color, resIcon, abbrev, dashed, labelpos
 ("user","Atendente",50,330,C["ext"],"mxgraph.aws4.users","USR",False,"b"),
 ("dev","Bruno (dev)",50,770,C["ext"],"mxgraph.aws4.user","DEV",False,"b"),
 ("apigw","API Gateway\nHTTP API",215,330,C["net"],"mxgraph.aws4.api_gateway","API",False,"b"),
 ("fargate","ECS Fargate\nAPI FastAPI (task)",500,250,C["compute"],"mxgraph.aws4.fargate","ECS",False,"t"),
 ("rds","RDS PostgreSQL\n+ pgvector (t4g.micro)",500,430,C["db"],"mxgraph.aws4.rds","RDS",False,"b"),
 ("migra","Lambda\nmigração",385,430,C["compute"],"mxgraph.aws4.lambda","λ",False,"b"),
 ("ingest","Lambda ingestão\n(fastembed)",680,430,C["compute"],"mxgraph.aws4.lambda","λ",False,"b"),
 ("s3","S3 docs (políticas .md)\nvia gateway endpoint",790,690,C["storage"],"mxgraph.aws4.s3","S3",False,"b"),
 ("ssm","SSM Parameter Store\nANTHROPIC_API_KEY",975,130,C["mgmt"],"mxgraph.aws4.systems_manager","SSM",False,"r"),
 ("ddb","DynamoDB\nconversas + resumos",1140,215,C["db"],"mxgraph.aws4.dynamodb","DDB",False,"b"),
 ("eb","EventBridge",975,300,C["integ"],"mxgraph.aws4.eventbridge","EB",False,"r"),
 ("sqs","SQS\nfila de resumo",975,440,C["integ"],"mxgraph.aws4.sqs","SQS",False,"l"),
 ("dlq","SQS DLQ\n(mensagens mortas)",1140,440,C["integ"],"mxgraph.aws4.sqs","DLQ",False,"b"),
 ("resumo","Lambda resumo\n(fora da VPC)",975,590,C["compute"],"mxgraph.aws4.lambda","λ",False,"l"),
 ("bedrock","Bedrock (passo 3.7)\nsubstitui a Anthropic",1140,700,C["ml"],"mxgraph.aws4.bedrock","BR",True,"b"),
 ("cfn","CloudFormation\n(gerado pelo CDK)",360,770,C["mgmt"],"mxgraph.aws4.cloudformation","CFN",False,"b"),
 ("ecr","ECR\nimagens Docker",520,770,C["compute"],"mxgraph.aws4.ecr","ECR",False,"b"),
 ("cw","CloudWatch\nLogs",975,770,C["mgmt"],"mxgraph.aws4.cloudwatch_2","CW",False,"b"),
 ("anth","API da Anthropic\n(Haiku 5.5)",1390,300,C["ext"],"mxgraph.aws4.internet_alt2","AI",False,"b"),
]
EDGES = [
 # src, dst, label, dashed, waypoints, labelxy
 ("user","apigw","HTTPS",False,[],None),
 ("apigw","fargate","VPC Link",False,[],None),
 ("fargate","rds","SQL 5432",False,[],(528,400)),
 ("fargate","anth","HTTPS pelo IP público (sem NAT)",False,[(920,262),(920,82),(1418,82)],(1170,82)),
 ("fargate","ssm","lê a chave",False,[(945,278),(945,158)],(890,230)),
 ("fargate","ddb","estado da conversa",False,[(1100,290),(1100,240)],(800,290)),
 ("fargate","eb","atendimento.encerrado",False,[(955,302),(955,328)],(760,302)),
 ("eb","sqs","regra",False,[],None),
 ("sqs","dlq","após N falhas",True,[],None),
 ("sqs","resumo","",False,[],None),
 ("resumo","anth","",False,[(1230,610),(1230,335)],None),
 ("resumo","ddb","grava resumo (idempotente)",False,[(1120,626),(1120,262)],(1120,560)),
 ("s3","ingest","ObjectCreated",False,[(818,458)],(818,600)),
 ("ingest","rds","token IAM",False,[],None),
 ("migra","rds","",False,[],None),
 ("dev","cfn","cdk deploy / destroy",False,[],None),
 ("cfn","ecr","",True,[],None),
]
nodes = {n[0]: n for n in NODES}

# ---------- drawio ----------
cells = ['<mxCell id="0"/>','<mxCell id="1" parent="0"/>']
for gid,lab,x,y,w,h,stroke,fill,dashed,gr in GROUPS:
    if gr:
        st=(f"points=[];outlineConnect=0;gradientColor=none;html=1;whiteSpace=wrap;fontSize=12;fontStyle=0;container=0;"
            f"shape=mxgraph.aws4.group;grIcon={gr};strokeColor={stroke};fillColor={fill};verticalAlign=top;align=left;"
            f"spacingLeft=30;fontColor={stroke};dashed={1 if dashed else 0};")
    else:
        st=f"fillColor=none;strokeColor={stroke};dashed=1;verticalAlign=top;fontStyle=0;fontColor={stroke};whiteSpace=wrap;html=1;"
    cells.append(f'<mxCell id="{gid}" value="{escape(lab,{chr(34):"&quot;"})}" style="{st}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
for nid,lab,x,y,col,ic,ab,dashed,lp in NODES:
    if ic in ("mxgraph.aws4.users","mxgraph.aws4.user","mxgraph.aws4.internet_alt2"):
        st=(f"sketch=0;outlineConnect=0;fontColor=#232F3E;gradientColor=none;fillColor={col};strokeColor=none;dashed=0;"
            f"verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;aspect=fixed;shape={ic};")
    else:
        st=(f"sketch=0;points=[];outlineConnect=0;fontColor=#232F3E;fillColor={col};strokeColor=#ffffff;dashed=0;"
            f"verticalLabelPosition=bottom;verticalAlign=top;align=center;html=1;fontSize=12;fontStyle=0;aspect=fixed;"
            f"shape=mxgraph.aws4.resourceIcon;resIcon={ic};{'opacity=50;' if dashed else ''}")
    st=st.replace("verticalLabelPosition=bottom;verticalAlign=top;align=center;",{"b":"verticalLabelPosition=bottom;verticalAlign=top;align=center;","t":"verticalLabelPosition=top;verticalAlign=bottom;align=center;","r":"labelPosition=right;verticalLabelPosition=middle;verticalAlign=middle;align=left;","l":"labelPosition=left;verticalLabelPosition=middle;verticalAlign=middle;align=right;"}[lp])
    v=escape(lab).replace("\n","&lt;br&gt;")
    cells.append(f'<mxCell id="{nid}" value="{v}" style="{st}" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{S}" height="{S}" as="geometry"/></mxCell>')
for i,(a,b,lab,d,pts,lxy) in enumerate(EDGES):
    st=f"endArrow=classic;html=1;strokeColor=#545B64;fontSize=11;labelBackgroundColor=#ffffff;{'dashed=1;' if d else ''}"
    arr="".join(f'<mxPoint x="{px}" y="{py}"/>' for px,py in pts)
    geo=f'<mxGeometry relative="1" as="geometry">{"<Array as=%spoints%s>%s</Array>" % (chr(34),chr(34),arr) if pts else ""}</mxGeometry>'
    cells.append(f'<mxCell id="e{i}" value="{escape(lab)}" style="{st}" edge="1" parent="1" source="{a}" target="{b}">{geo}</mxCell>')
xml=(f'<mxfile host="app.diagrams.net"><diagram id="fase3" name="Fase 3 na AWS"><mxGraphModel dx="1500" dy="960" grid="1" gridSize="10" '
     f'guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="{W}" pageHeight="{H}" math="0" shadow="0">'
     f'<root>{"".join(cells)}</root></mxGraphModel></diagram></mxfile>')
open("docs/arquitetura/copiloto-aws-fase3.drawio","w").write(xml)

# ---------- svg preview ----------
o=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Helvetica, Arial, sans-serif">',
   '<defs><marker id="ar" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto"><path d="M0,0 L10,4 L0,8 z" fill="#545B64"/></marker></defs>',
   f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
for gid,lab,x,y,w,h,stroke,fill,dashed,gr in GROUPS:
    gd=' stroke-dasharray="6 4"' if dashed else ''
    o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{gd}/>')
    o.append(f'<text x="{x+8}" y="{y+17}" font-size="13" fill="{stroke}" font-weight="600">{html.escape(lab)}</text>')
def center(n): return (n[2]+S/2, n[3]+S/2)
def clip(cx,cy,tx,ty,pad=4):
    dx,dy=tx-cx,ty-cy; h=S/2+pad
    t=min(h/abs(dx) if dx else 1e9, h/abs(dy) if dy else 1e9)
    return cx+dx*t, cy+dy*t
labels=[]
for a,b,lab,d,pts,lxy in EDGES:
    (ax,ay),(bx,by)=center(nodes[a]),center(nodes[b])
    f=pts[0] if pts else (bx,by); l=pts[-1] if pts else (ax,ay)
    def edge_pt(n,cx,cy,w):
        x0,y0=n[2],n[3]
        if pts and y0<w[1]<y0+S and abs(w[0]-cx)>S/2: return ((x0+S+3) if w[0]>cx else (x0-3), w[1])
        if pts and x0<w[0]<x0+S and abs(w[1]-cy)>S/2: return (w[0], (y0+S+3) if w[1]>cy else (y0-3))
        return clip(cx,cy,*w)
    sx,sy=edge_pt(nodes[a],ax,ay,f); ex,ey=edge_pt(nodes[b],bx,by,l)
    P=[(sx,sy)]+list(pts)+[(ex,ey)]
    dash=' stroke-dasharray="5 4"' if d else ''
    pp=" ".join(f"{px:.1f},{py:.1f}" for px,py in P)
    o.append(f'<polyline points="{pp}" fill="none" stroke="#545B64" stroke-width="1.4"{dash} marker-end="url(#ar)"/>')
    if lab: labels.append((lxy if lxy else ((sx+ex)/2,(sy+ey)/2))+(lab,))
for nid,lab,x,y,col,ic,ab,dashed,lp in NODES:
    op=' opacity="0.5"' if dashed else ''
    rx = S/2 if col==C["ext"] else 6
    o.append(f'<g{op}><rect x="{x}" y="{y}" width="{S}" height="{S}" rx="{rx}" fill="{col}"/>'
             f'<text x="{x+S/2}" y="{y+S/2+5}" font-size="15" fill="#fff" text-anchor="middle" font-weight="700">{html.escape(ab)}</text></g>')
    ls=lab.split("\n"); n=len(ls)
    for i,line in enumerate(ls):
        if lp=="b": tx,ty,anc=x+S/2,y+S+16+i*14,"middle"
        elif lp=="t": tx,ty,anc=x+S/2,y-6-(n-1-i)*14,"middle"
        elif lp=="r": tx,ty,anc=x+S+6,y+S/2+4-(n-1)*7+i*14,"start"
        else: tx,ty,anc=x-6,y+S/2+4-(n-1)*7+i*14,"end"
        o.append(f'<text x="{tx}" y="{ty}" font-size="12" fill="#232F3E" text-anchor="{anc}"{op}>{html.escape(line)}</text>')
for x,y,lab in labels:
    w=len(lab)*6.2+8
    o.append(f'<rect x="{x-w/2:.1f}" y="{y-9:.1f}" width="{w:.1f}" height="16" fill="#fff" opacity="0.92"/>'
             f'<text x="{x:.1f}" y="{y+3:.1f}" font-size="11" fill="#545B64" text-anchor="middle">{html.escape(lab)}</text>')
o.append(f'<text x="190" y="885" font-size="12" fill="#545B64">Tracejado = futuro ou interno. Sem NAT Gateway: o Fargate sai para a internet pelo IP público; as Lambdas na VPC só falam com o RDS e com o S3 (gateway endpoint).</text>')
o.append('</svg>')
open("docs/arquitetura/copiloto-aws-fase3.svg","w").write("\n".join(o))
