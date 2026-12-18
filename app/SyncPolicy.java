package local.fotoo.geopense;

import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Locale;
import java.util.Objects;

/** Pure timing/constraint rules. Android job scheduling and transport are separate. */
public final class SyncPolicy {
  private SyncPolicy() {}
  public enum Charging { REQUIRED, PREFERRED, ANY }
  public static final class Settings {
    public final int hour, minute;
    public final Charging charging;
    public final boolean wifiOnly, batteryNotLow;
    public Settings(int hour, int minute, Charging charging, boolean wifiOnly, boolean batteryNotLow) {
      LocalTime.of(hour, minute);
      this.hour=hour; this.minute=minute; this.charging=Objects.requireNonNull(charging);
      this.wifiOnly=wifiOnly; this.batteryNotLow=batteryNotLow;
    }
  }
  public static final class Decision {
    public final boolean run;
    public final String reason;
    private Decision(boolean run, String reason) { this.run=run; this.reason=reason; }
  }
  private static final DateTimeFormatter CLOCK=DateTimeFormatter.ofPattern("HH:mm", Locale.KOREA);
  private static boolean earlier(ZonedDateTime a,ZonedDateTime b) { return a.toInstant().isBefore(b.toInstant()); }
  private static LocalDate successDate(ZonedDateTime now,long previous) {
    return previous<=0 ? null : Instant.ofEpochMilli(previous).atZone(now.getZone()).toLocalDate();
  }
  public static boolean sameLocalDay(ZonedDateTime now,long lastSuccessEpochMillis) {
    return now.toLocalDate().equals(successDate(now,lastSuccessEpochMillis));
  }
  public static ZonedDateTime nominal(Settings s,LocalDate date,ZoneId zone) {
    return ZonedDateTime.of(date,LocalTime.of(s.hour,s.minute),zone);
  }
  public static ZonedDateTime fallbackAt(Settings s,LocalDate date,ZoneId zone) {
    final ZonedDateTime start=nominal(s,date,zone);
    final ZonedDateTime lastMinute=ZonedDateTime.of(date,LocalTime.of(23,59),zone);
    if(earlier(lastMinute,start))return start;
    final ZonedDateTime delay=start.plusHours(2);
    return earlier(lastMinute,delay) ? lastMinute : delay;
  }
  public static ZonedDateTime nextNominal(Settings s,ZonedDateTime now,long lastSuccessEpochMillis) {
    LocalDate today=now.toLocalDate(), success=successDate(now,lastSuccessEpochMillis);
    if(success!=null&&!success.isBefore(today))return nominal(s,success.plusDays(1),now.getZone());
    return nominal(s,today,now.getZone());
  }
  public static Decision evaluate(Settings s, ZonedDateTime now, long lastSuccessEpochMillis,
      boolean manual, boolean wifi, boolean network, boolean charging, boolean batteryLow) {
    final LocalDate day=now.toLocalDate();
    final ZoneId zone=now.getZone();
    if(!manual) {
      final LocalDate success=successDate(now,lastSuccessEpochMillis);
      if(success!=null&&!success.isBefore(day))
        return new Decision(false,"오늘 자동 동기화 완료");
      final ZonedDateTime start=nominal(s,day,zone);
      if(earlier(now,start))
        return new Decision(false,"설정 시각 "+CLOCK.format(start)+"까지 대기");
    }
    if(!network)return new Decision(false,"인터넷 연결 대기");
    if(s.wifiOnly&&!wifi)return new Decision(false,"Wi-Fi 연결 대기");
    if(s.batteryNotLow&&batteryLow)return new Decision(false,"배터리가 낮아 대기");
    if(s.charging==Charging.REQUIRED&&!charging)return new Decision(false,"충전 연결 대기");
    if(!manual&&s.charging==Charging.PREFERRED&&!charging) {
      final ZonedDateTime fallback=fallbackAt(s,day,zone);
      if(earlier(now,fallback))
        return new Decision(false,"충전 우선 · "+CLOCK.format(fallback)+"까지 대기");
    }
    return new Decision(true,manual?"지금 동기화 가능":"조건 충족 · 자동 동기화 가능");
  }
  private static Decision sample(Settings s,ZonedDateTime t,boolean wifi,boolean charger,boolean low) {
    return evaluate(s,t,0,false,wifi,true,charger,low);
  }
  public static String example(Settings s) {
    ZoneId zone=ZoneId.of("Asia/Seoul"); LocalDate day=LocalDate.of(2026,7,1);
    ZonedDateTime t=nominal(s,day,zone);
    String clock=CLOCK.format(t);
    Decision primary=sample(s,t,true,true,false);
    StringBuilder b=new StringBuilder(clock).append("에 Wi-Fi·충전 연결, 배터리 정상 → ")
      .append(primary.run?"실행":primary.reason);
    if(s.charging==Charging.REQUIRED) {
      b.append("\n같은 시각에 미충전 → ").append(sample(s,t,true,false,false).reason);
    } else if(s.charging==Charging.PREFERRED) {
      ZonedDateTime ft=fallbackAt(s,day,zone);
      Decision normal=sample(s,t,true,false,false);
      if(!normal.run)
        b.append("\n같은 시각에 미충전 → ").append(normal.reason);
      Decision fallback=sample(s,ft,true,false,false);
      b.append("\n").append(CLOCK.format(ft)).append("에도 미충전, 다른 조건 충족 → ")
        .append(fallback.run?"실행":fallback.reason);
    } else {
      b.append("\n같은 시각에 미충전 → ").append(sample(s,t,true,false,false).run?"실행":"대기");
    }
    Decision wifi=sample(s,t,false,true,false);
    b.append("\nWi-Fi가 없고 모바일 인터넷만 연결 → ").append(wifi.run?"실행":wifi.reason);
    Decision battery=sample(s,t,true,true,true);
    b.append("\n배터리가 낮음 → ").append(battery.run?"실행":battery.reason);
    return b.toString();
  }
}
