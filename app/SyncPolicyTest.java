package local.fotoo.geopense;

import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import static local.fotoo.geopense.SyncPolicy.Charging.*;

public final class SyncPolicyTest {
  private static int tests;
  private static void expect(boolean value,String label) { tests++; if(!value)throw new AssertionError(label); }
  private static SyncPolicy.Settings s(int hour,int minute,SyncPolicy.Charging c) { return new SyncPolicy.Settings(hour,minute,c,true,true); }
  private static long epoch(ZonedDateTime t) { return t.toInstant().toEpochMilli(); }
  private static boolean run(SyncPolicy.Settings s,ZonedDateTime t,long success,boolean manual,
      boolean wifi,boolean network,boolean charging,boolean low) {
    return SyncPolicy.evaluate(s,t,success,manual,wifi,network,charging,low).run;
  }
  public static void main(String[] ignored) {
    ZoneId seoul=ZoneId.of("Asia/Seoul"); LocalDate today=LocalDate.of(2026,12,13);
    ZonedDateTime nominal=today.atTime(21,10).atZone(seoul);
    SyncPolicy.Settings required=s(21,10,REQUIRED), preferred=s(21,10,PREFERRED), any=s(21,10,ANY);
    expect(!run(required,nominal.minusSeconds(1),0,false,true,true,true,false),"automatic never before selected time");
    expect(run(required,nominal,0,false,true,true,true,false),"automatic allowed at selected time");
    expect(!run(required,nominal,0,false,true,true,false,false),"required charge respected");
    expect(!run(required,nominal,0,true,true,true,false,false),"manual cannot override required charge");
    expect(!run(required,nominal,0,true,true,true,true,true),"manual cannot override battery guard");
    expect(!run(required,nominal,0,true,false,true,true,false),"manual cannot override Wi-Fi");
    expect(!run(required,nominal,0,true,true,false,true,false),"transport must exist");
    expect(run(required,nominal.minusHours(1),0,true,true,true,true,false),"manual may override selected hour");
    expect(!run(preferred,nominal.plusMinutes(119),0,false,true,true,false,false),"prefer charging within delay");
    expect(run(preferred,nominal.plusHours(2),0,false,true,true,false,false),"fallback allowed at inclusive deadline");
    expect(run(preferred,nominal,0,true,true,true,false,false),"manual can override soft charging preference");
    expect(run(preferred,nominal,0,false,true,true,true,false),"charging preferred does not delay a plugged device");
    expect(run(any,nominal,0,false,true,true,false,false),"ignore charger if configured");
    expect(!run(any,nominal.plusMinutes(5),epoch(nominal),false,true,true,true,false),"at most one automated completion per local day");
    expect(run(any,nominal.plusMinutes(5),epoch(nominal),true,true,true,true,false),"explicit retry can be manually started after daily automated completion");
    expect(run(any,nominal.plusDays(1),epoch(nominal),false,true,true,false,false),"new local day eligible");
    expect(!run(any,nominal,epoch(nominal.plusDays(1)),false,true,true,true,false),"timezone change or clock set back cannot duplicate an automatic day");
    expect(run(any,nominal.plusMinutes(7),0,false,true,true,false,false),"failed job with no completion can retry");
    expect(SyncPolicy.nextNominal(any,nominal.minusMinutes(10),0).equals(nominal),"next nominal today");
    expect(SyncPolicy.nextNominal(any,nominal.plusMinutes(7),0).equals(nominal),"missed nominal stays due");
    expect(SyncPolicy.nextNominal(any,nominal.plusMinutes(7),epoch(nominal)).equals(nominal.plusDays(1)),"success creates tomorrow job");
    SyncPolicy.Settings mobile=new SyncPolicy.Settings(21,10,ANY,false,false);
    expect(run(mobile,nominal,0,false,false,true,false,true),"mobile data and low battery can be allowed explicitly");
    SyncPolicy.Settings late=s(23,30,PREFERRED);
    ZonedDateTime lateT=today.atTime(23,30).atZone(seoul);
    expect(SyncPolicy.fallbackAt(late,today,seoul).equals(today.atTime(23,59).atZone(seoul)),"late preferred capped within local day");
    expect(!run(late,lateT,0,false,true,true,false,false),"preferred waits until late fallback");
    expect(run(late,lateT.plusMinutes(29),0,false,true,true,false,false),"late preference eventually permits today's send");
    expect(SyncPolicy.example(late).contains("23:59"),"example uses actual late fallback");
    expect(SyncPolicy.example(required).contains("충전 연결 대기"),"example agrees with hard condition decision");
    expect(SyncPolicy.example(mobile).contains("모바일 인터넷만 연결 → 실행"),"examples use configured network policy");
    ZoneId ny=ZoneId.of("America/New_York");
    ZonedDateTime dst=SyncPolicy.nominal(s(2,30,ANY),LocalDate.of(2026,3,8),ny);
    expect(dst.getHour()==3&&dst.getMinute()==30,"nonexistent spring clock time resolves naturally");
    expect(SyncPolicy.sameLocalDay(nominal,epoch(nominal.minusHours(1))),"success in current local day is detected");
    System.out.println("SyncPolicy: "+tests+" checks passed");
  }
}
