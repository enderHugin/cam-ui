// busca_codigo.c
// El código de la claqueta (SYNC_CODE en camui.py): el código en blanco y negro que se confunda lo menos posible consigo mismo en ratos cortos.
// gcc -O3 -march=native -ffast-math busca_codigo.c -o busca -lm;  ./busca 11 420 > codigo.txt   (semilla, segundos)
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#define N 1023
#define K 2
#define S (N*K)
static unsigned char c[N], b[N]; static float x[3][S]; 
static const int LAG=(int)(6.6/0.04685); static const int W[2]={32,56}; // 1,5 y 2,6 s
static float best[3][2][S];
static unsigned long long r=88172645463325252ULL; static double rnd(){r^=r<<13;r^=r>>7;r^=r<<17;return (r%1000003)/1000003.0;}
static void suave(int a,int z){ // a,z trozos: rehace las ondas de tres camaras (30, 15 y 10 fps)
  static const float k[3][7]={{0,0,.0f,1,.0f,0,0},{0,0,.25f,.5f,.25f,0,0},{0,.1f,.25f,.3f,.25f,.1f,0}};
  for(int w=0;w<3;w++)for(int i=a*K;i<z*K;i++){float s=0;for(int j=-3;j<=3;j++){int t=i+j;if(t<0)t=0;if(t>=S)t=S-1;s+=k[w][j+3]*c[t/K];}x[w][i]=s;}
}
static double coste(int a,int z,double*peor){ // a,z: en pasos, ratos que empiezan ahi
  double t=0;*peor=0;
  for(int w=0;w<3;w++)for(int q=0;q<2;q++){int L=W[q];
    for(int i=a;i<z&&i+L<=S;i+=2){float sx=0,vx=0;for(int j=0;j<L;j++){sx+=x[w][i+j];vx+=x[w][i+j]*x[w][i+j];}vx-=sx*sx/L;float m=0;
      for(int l=3;l<=LAG;l++)for(int s=-1;s<=1;s+=2){int o=i+s*l;if(o<0||o+L>S)continue;float sy=0,vy=0,p=0;const float*u=x[w]+i,*v=x[w]+o;for(int j=0;j<L;j++){sy+=v[j];vy+=v[j]*v[j];p+=u[j]*v[j];}vy-=sy*sy/L;float R=(p-sx*sy/L)/sqrtf(fmaxf(vx*vy,1e-6f));if(R>m)m=R;}
      if(vx<L*0.06f)m+=0.3f; double e=m*m;e*=e;e*=e;t+=e*(q?1.6:1.0);if(m>*peor)*peor=m;}}
  return t;}
int main(int ac,char**av){r+=atoi(av[1])*7919ULL;double secs=atof(av[2]);for(int i=0;i<200;i++)rnd();
  for(int i=0;i<N;i++){c[i]=rnd()<.5;if(i>3&&c[i]==c[i-1]&&c[i]==c[i-2]&&c[i]==c[i-3])c[i]=!c[i-1];}
  suave(0,N);double pe,ini=coste(0,S,&pe);fprintf(stderr,"al empezar %.1f\n",ini);
  double T=0.35;long it=0,ok=0;struct timespec;extern long time(long*);long t0=time(0);
  while(time(0)-t0<secs){double f=(time(0)-t0)/secs;T=0.30*pow(0.02,f);it++;
    int i=rnd()*N,n=1+(int)(rnd()*3);int a=i-60,z=i+n+4;if(a<0)a=0;if(z>N)z=N;double p1,p2;
    // solo cambian los ratos que tocan i (y, algo menos, los que se comparan con el: se corrige con repasos)
    double o=coste(a*K,z*K,&p1);memcpy(b,c,N);for(int j=0;j<n&&i+j<N;j++)c[i+j]=rnd()<.5;int bad=0;for(int j=i-5<0?0:i-5;j<i+n+5&&j+4<N;j++)if(c[j]==c[j+1]&&c[j]==c[j+2]&&c[j]==c[j+3]&&c[j]==c[j+4])bad=1;
    if(bad||!memcmp(b,c,N)){memcpy(c,b,N);continue;}
    int sa=i-3<0?0:i-3,sz=i+n+3>N?N:i+n+3;suave(sa,sz);double q=coste(a*K,z*K,&p2);
    if(q<o||rnd()<exp((o-q)/T))ok++;else{memcpy(c,b,N);suave(sa,sz);}
  }
  double fin=coste(0,S,&pe);fprintf(stderr,"al acabar %.1f (peor %.2f), %ld cambios probados\n",fin,pe,it);
  for(int i=0;i<N;i++)putchar('0'+c[i]);putchar('\n');}
