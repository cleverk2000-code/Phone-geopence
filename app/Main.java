package local.fotoo.geopense;

import android.Manifest;
import android.app.Activity;
import android.app.TimePickerDialog;
import android.app.job.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.database.DatabaseUtils;
import android.database.sqlite.*;
import android.media.ExifInterface;
import android.net.*;
import android.os.*;
import android.provider.MediaStore;
import android.view.*;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.content.res.Configuration;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import java.time.*;
import java.util.concurrent.*;

public final class Main extends Activity {
  static final int DAILY=921,FALLBACK=922,NOW=923;
  static final Uri PICTURES=MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
  static final int BATCH=24,SCAN_BATCHES=26,SEND_BATCHES=14;
  static SharedPreferences prefs(Context c){return c.getSharedPreferences("sync",MODE_PRIVATE);}
  static String photoPermission(){return Build.VERSION.SDK_INT>=33?Manifest.permission.READ_MEDIA_IMAGES:Manifest.permission.READ_EXTERNAL_STORAGE;}
  static boolean permission(Context c){return c.checkSelfPermission(photoPermission())==PackageManager.PERMISSION_GRANTED&&c.checkSelfPermission(Manifest.permission.ACCESS_MEDIA_LOCATION)==PackageManager.PERMISSION_GRANTED;}
  static boolean paired(Context c){
    SharedPreferences p=prefs(c);
    return !p.getString("url","").isEmpty()&&p.getString("key","").matches("[a-f0-9]{64}");
  }
  static SyncPolicy.Settings settings(Context c){
    SharedPreferences p=prefs(c);
    SyncPolicy.Charging charge;
    try{charge=SyncPolicy.Charging.valueOf(p.getString("charge","PREFERRED"));}
    catch(IllegalArgumentException e){charge=SyncPolicy.Charging.PREFERRED;}
    return new SyncPolicy.Settings(p.getInt("hour",21),p.getInt("minute",0),charge,p.getBoolean("wifi",true),p.getBoolean("battery",true));
  }
  static final class Conditions {
    final boolean wifi,network,charging,batteryLow;
    Conditions(Context c){
      ConnectivityManager manager=c.getSystemService(ConnectivityManager.class);
      Network n=manager.getActiveNetwork();
      NetworkCapabilities capabilities=n==null?null:manager.getNetworkCapabilities(n);
      network=capabilities!=null&&capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)&&
        (capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)||capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED));
      wifi=network&&capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
      Intent battery=c.registerReceiver(null,new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
      if(battery==null){charging=false;batteryLow=false;return;}
      charging=battery.getIntExtra(BatteryManager.EXTRA_PLUGGED,0)!=0;
      int level=battery.getIntExtra(BatteryManager.EXTRA_LEVEL,-1),scale=battery.getIntExtra(BatteryManager.EXTRA_SCALE,-1);
      batteryLow=level>=0&&scale>0&&level*100/scale<=15&&!charging;
    }
  }
  static SyncPolicy.Decision decision(Context c,SyncPolicy.Settings s,boolean manual){
    Conditions d=new Conditions(c);boolean hasDestination=paired(c);
    return SyncPolicy.evaluate(s,ZonedDateTime.now(),prefs(c).getLong("dailySuccess",0),manual,
      !hasDestination||d.wifi,!hasDestination||d.network,d.charging,d.batteryLow);
  }
  static JobInfo job(Context c,int id,long delay,SyncPolicy.Settings s,boolean charging){
    JobInfo.Builder b=new JobInfo.Builder(id,new ComponentName(c,MediaJob.class))
      .setMinimumLatency(Math.max(0,delay))
      .setRequiresCharging(charging)
      .setRequiresBatteryNotLow(s.batteryNotLow)
      .setBackoffCriteria(30*60_000L,JobInfo.BACKOFF_POLICY_EXPONENTIAL);
    if(id!=NOW)b.setPersisted(true);
    if(paired(c)){
      if(s.wifiOnly)b.setRequiredNetwork(new NetworkRequest.Builder()
        .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
        .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build());
      else b.setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY);
    }
    return b.build();
  }
  static boolean dailyJobs(Context c,boolean replace){
    SharedPreferences p=prefs(c);
    if(!p.getBoolean("enabled",false)||!permission(c))return false;
    SyncPolicy.Settings s=settings(c); JobScheduler js=c.getSystemService(JobScheduler.class);
    ZonedDateTime now=ZonedDateTime.now();
    ZonedDateTime first=SyncPolicy.nextNominal(s,now,p.getLong("dailySuccess",0));
    long current=now.toInstant().toEpochMilli();
    boolean ok=true;
    if(replace||js.getPendingJob(DAILY)==null){
      long wait=first.toInstant().toEpochMilli()-current;
      ok=js.schedule(job(c,DAILY,wait,s,s.charging!=SyncPolicy.Charging.ANY))==JobScheduler.RESULT_SUCCESS;
    }
    if(s.charging==SyncPolicy.Charging.PREFERRED){
      if(replace||js.getPendingJob(FALLBACK)==null){
        long wait=SyncPolicy.fallbackAt(s,first.toLocalDate(),now.getZone()).toInstant().toEpochMilli()-current;
        ok=(js.schedule(job(c,FALLBACK,wait,s,false))==JobScheduler.RESULT_SUCCESS)&&ok;
      }
    }else if(replace){js.cancel(FALLBACK);}
    return ok;
  }
  static boolean manualJob(Context c){
    if(!prefs(c).getBoolean("enabled",false)||!permission(c))return false;
    SyncPolicy.Settings s=settings(c); SyncPolicy.Decision d=decision(c,s,true);
    if(!d.run){result(c,"수동 실행 대기 · "+d.reason);return false;}
    JobScheduler js=c.getSystemService(JobScheduler.class);
    if(js.getPendingJob(NOW)!=null)return true;
    return js.schedule(job(c,NOW,0,s,s.charging==SyncPolicy.Charging.REQUIRED))==JobScheduler.RESULT_SUCCESS;
  }
  static void result(Context c,String msg){
    prefs(c).edit().putLong("lastRun",System.currentTimeMillis()).putString("status",msg).apply();
  }
  static final class Store extends SQLiteOpenHelper {
    Store(Context c){super(c,"photosync.db",null,1);}
    public void onCreate(SQLiteDatabase db){
      db.execSQL("CREATE TABLE meta (k TEXT PRIMARY KEY,v INTEGER NOT NULL)");
      db.execSQL("CREATE TABLE queue (id TEXT PRIMARY KEY,taken INTEGER NOT NULL,lat REAL NOT NULL,lon REAL NOT NULL)");
    }
    public void onUpgrade(SQLiteDatabase db,int old,int n){throw new UnsupportedOperationException();}
  }
  static long meta(SQLiteDatabase db,String key,long defaultValue){
    try(Cursor c=db.rawQuery("SELECT v FROM meta WHERE k=?",new String[]{key})){return c.moveToFirst()?c.getLong(0):defaultValue;}
  }
  static void put(SQLiteDatabase db,String key,long v){db.execSQL("INSERT OR REPLACE INTO meta VALUES(?,?)",new Object[]{key,v});}
  static String idFor(String salt,long row,long taken)throws Exception{
    byte[] hash=MessageDigest.getInstance("SHA-256").digest((salt+":"+row+":"+taken).getBytes(StandardCharsets.UTF_8));
    StringBuilder s=new StringBuilder();for(byte b:hash)s.append(String.format(Locale.ROOT,"%02x",b&255));return s.toString();
  }
  static double round(double x){return Math.round(x*100_000d)/100_000d;}
  static final class Candidate {
    final long id,added,taken;
    Candidate(Cursor c){id=c.getLong(0);added=c.getLong(1);taken=c.getLong(2);}
  }
  static int collect(Context ctx,SQLiteDatabase db)throws Exception{
    SharedPreferences p=prefs(ctx); long after=p.getLong("since",Long.MAX_VALUE), end=System.currentTimeMillis()/1000;
    long last=meta(db,"added",after), rid=meta(db,"rid",0);
    ArrayList<Candidate> rows=new ArrayList<>();
    Bundle q=new Bundle();q.putString(ContentResolver.QUERY_ARG_SQL_SELECTION,
      "relative_path = ? AND is_pending = 0 AND is_trashed = 0 AND (date_added > ? OR (date_added = ? AND _id > ?))");
    q.putStringArray(ContentResolver.QUERY_ARG_SQL_SELECTION_ARGS,new String[]{"DCIM/Camera/",String.valueOf(last),String.valueOf(last),String.valueOf(rid)});
    q.putStringArray(ContentResolver.QUERY_ARG_SORT_COLUMNS,new String[]{"date_added","_id"});
    q.putInt(ContentResolver.QUERY_ARG_SORT_DIRECTION,ContentResolver.QUERY_SORT_DIRECTION_ASCENDING);
    q.putInt(ContentResolver.QUERY_ARG_LIMIT,BATCH);
    try(Cursor c=ctx.getContentResolver().query(PICTURES,new String[]{"_id","date_added","datetaken"},q,null)){
      if(c==null)throw new IOException("MediaStore unavailable");while(rows.size()<BATCH&&c.moveToNext())rows.add(new Candidate(c));
    }
    for(Candidate c:rows){
      if(!prefs(ctx).getBoolean("enabled",false)||Thread.currentThread().isInterrupted())return 0;
      Uri photo=MediaStore.setRequireOriginal(ContentUris.withAppendedId(PICTURES,c.id));
      long t=c.taken; float[] latlon=new float[2]; boolean has=false;
      try(InputStream in=ctx.getContentResolver().openInputStream(photo)){
        if(in==null)throw new IOException("unready");
        ExifInterface exif=new ExifInterface(in);
        if(t<100_000_000_000L)t=exif.getDateTimeOriginal();
        has=exif.getLatLong(latlon)&&Float.isFinite(latlon[0])&&Float.isFinite(latlon[1])&&
          Math.abs(latlon[0])<=90&&Math.abs(latlon[1])<=180&&(latlon[0]!=0||latlon[1]!=0);
      }catch(FileNotFoundException e){if(end-c.added<300)return 0;}
       catch(IOException e){if(end-c.added<300)return 0;}
      if(DatabaseUtils.queryNumEntries(db,"queue")>=10000)return 0;
      db.beginTransaction();try{
        if(has&&t>=100_000_000_000L&&t/1000<=end+86400){
          db.execSQL("INSERT OR IGNORE INTO queue VALUES(?,?,?,?)",new Object[]{idFor(p.getString("source",""),c.id,t),t/1000,round(latlon[0]),round(latlon[1])});
          put(db,"found",meta(db,"found",0)+1);
        }else put(db,"skipped",meta(db,"skipped",0)+1);
        put(db,"added",c.added);put(db,"rid",c.id);db.setTransactionSuccessful();
      }finally{db.endTransaction();}
    }
    return rows.size();
  }
  static URL endpoint(String s)throws Exception{
    URL u=new URL(s);
    if(!"https".equals(u.getProtocol())||u.getHost().isEmpty()||u.getUserInfo()!=null||u.getQuery()!=null||
       u.getRef()!=null||!"/api/fotoo_phone/v1/ingest".equals(u.getPath()))throw new IllegalArgumentException();
    return u;
  }
  static int send(Context c,SQLiteDatabase db)throws Exception{
    SharedPreferences p=prefs(c);String raw=p.getString("url",""),key=p.getString("key","");
    if(raw.isEmpty()||!key.matches("[a-f0-9]{64}"))return 0;
    JSONArray batch=new JSONArray();ArrayList<String> ids=new ArrayList<>();
    try(Cursor cur=db.rawQuery("SELECT id,taken,lat,lon FROM queue ORDER BY taken,id LIMIT 50",null)){
      while(cur.moveToNext()){
        String id=cur.getString(0);ids.add(id);
        batch.put(new JSONObject().put("id",id).put("taken_utc",cur.getLong(1)).put("latitude",cur.getDouble(2)).put("longitude",cur.getDouble(3)));
      }
    }
    if(ids.isEmpty())return 0;
    if(!p.getBoolean("enabled",false)||Thread.currentThread().isInterrupted())throw new InterruptedIOException();
    ConnectivityManager cm=c.getSystemService(ConnectivityManager.class);Network net=cm.getActiveNetwork();
    NetworkCapabilities nc=net==null?null:cm.getNetworkCapabilities(net);
    if(nc==null||!nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)||
      (!nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)&&(settings(c).wifiOnly||!nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED))))throw new IOException("Waiting for selected network");
    byte[] body=new JSONObject().put("photos",batch).toString().getBytes(StandardCharsets.UTF_8);
    HttpURLConnection http=(HttpURLConnection)net.openConnection(endpoint(raw));
    try{
      http.setInstanceFollowRedirects(false);http.setConnectTimeout(5000);http.setReadTimeout(5000);
      http.setRequestMethod("POST");http.setDoOutput(true);
      http.setRequestProperty("Content-Type","application/json");
      http.setRequestProperty("X-Fotoo-Key",key);
      http.setFixedLengthStreamingMode(body.length);
      try(OutputStream out=http.getOutputStream()){out.write(body);}
      if(http.getResponseCode()!=200)throw new IOException("HA rejected batch");
      byte[] response=new byte[513];int size=0,n;
      try(InputStream in=http.getInputStream()){while(size<response.length&&(n=in.read(response,size,response.length-size))>0)size+=n;}
      if(size>512||new JSONObject(new String(response,0,size,StandardCharsets.UTF_8)).optInt("accepted",-1)!=ids.size())throw new IOException("HA did not commit the complete batch");
      db.beginTransaction();try{
        for(String id:ids)db.delete("queue","id=?",new String[]{id});
        put(db,"sent",meta(db,"sent",0)+ids.size());db.setTransactionSuccessful();
      }finally{db.endTransaction();}
    }finally{http.disconnect();}
    return ids.size();
  }
  public static final class MediaJob extends JobService {
    static final ExecutorService exec=Executors.newSingleThreadExecutor();
    final HashMap<Integer,Future<?>> running=new HashMap<>();
    final HashMap<Integer,JobParameters> active=new HashMap<>();
    public boolean onStartJob(JobParameters jp){
      if(!prefs(this).getBoolean("enabled",false)||!permission(this))return false;
      int jobId=jp.getJobId();boolean manual=jobId==NOW;active.put(jobId,jp);
      running.put(jobId,exec.submit(()->{
        String call=manual?"수동 · ":"자동 · ", outcome="";
        boolean done=false,retry=false,already=false;
        try(Store store=new Store(this)){
          if(!prefs(this).getBoolean("enabled",false)||Thread.currentThread().isInterrupted())throw new InterruptedIOException();
          SyncPolicy.Settings s=settings(this);
          SyncPolicy.Decision policy=decision(this,s,manual);
          if(!policy.run){
            already=!manual&&SyncPolicy.sameLocalDay(ZonedDateTime.now(),prefs(this).getLong("dailySuccess",0));
            if(!already)outcome=call+"조건 대기 · "+policy.reason;
            retry=!already&&!manual;
          }else{
            SQLiteDatabase d=store.getWritableDatabase();
            long beforeFound=meta(d,"found",0),beforeSent=meta(d,"sent",0),beforeSkip=meta(d,"skipped",0);
            int lastRead=0;
            for(int i=0;i<SCAN_BATCHES;i++){lastRead=collect(this,d);if(lastRead<BATCH)break;}
            if(Thread.currentThread().isInterrupted())throw new InterruptedIOException();
            for(int i=0;i<SEND_BATCHES;i++){
              if(paired(this)&&!decision(this,s,manual).run)break;
              if(send(this,d)==0)break;
            }
            long added=meta(d,"found",0)-beforeFound,sent=meta(d,"sent",0)-beforeSent, skipped=meta(d,"skipped",0)-beforeSkip;
            long left=DatabaseUtils.queryNumEntries(d,"queue");
            retry=lastRead==BATCH||(paired(this)&&left>0);
            done=!retry;
            if(done){
              // Save before allowing another queued scheduler job to evaluate the same day.
              prefs(this).edit().putLong("dailySuccess",System.currentTimeMillis()).apply();
            }
            outcome=call+(paired(this)?"HA에 "+sent+"건 저장":"폰에 "+added+"건 추가")+
              (skipped>0?" · 위치 없음 "+skipped+"건":"")+(retry?" · 나머지는 다시 시도":"");
          }
        }catch(SecurityException e){
          outcome=call+"사진 접근 권한이 필요합니다";retry=!manual;
        }catch(InterruptedIOException e){
          outcome=call+"작업이 중단됐습니다";retry=!manual;
        }catch(Exception e){
          outcome=call+"수집 또는 HA 전송 실패 · 대기열은 유지됨";retry=true;
        }
        final String status=outcome;final boolean roll=done||already,resend=retry;
        new Handler(Looper.getMainLooper()).post(()->{
          if(active.get(jobId)!=jp)return;
          active.remove(jobId);running.remove(jobId);
          if(!status.isEmpty())result(this,status);
          boolean stillOn=prefs(this).getBoolean("enabled",false)&&permission(this);
          jobFinished(jp,stillOn&&resend);
          if(stillOn&&roll)dailyJobs(this,true);
          else if(stillOn&&!resend&&!manual)new Handler(Looper.getMainLooper()).post(()->dailyJobs(this,false));
        });
      }));
      return true;
    }
    public boolean onStopJob(JobParameters jp){
      int id=jp.getJobId();
      if(active.get(id)==jp){active.remove(id);Future<?> f=running.remove(id);if(f!=null)f.cancel(true);}
      return prefs(this).getBoolean("enabled",false)&&permission(this);
    }
  }
  public static final class Boot extends BroadcastReceiver {
    public void onReceive(Context c,Intent i){
      String act=i.getAction();
      if(Intent.ACTION_BOOT_COMPLETED.equals(act)||Intent.ACTION_TIME_CHANGED.equals(act)||Intent.ACTION_TIMEZONE_CHANGED.equals(act)){
        dailyJobs(c,true);
      }
    }
  }
  private TextView state, detail, pairState, counts[], privacy, example, lastRun, permissionDetail;
  private Switch wifiToggle, batteryToggle;
  private Spinner chargeSelect;
  private Button timeButton, permissionButton;
  private int pickedHour, pickedMinute;
  private EditText input;
  private Button primary, syncNow, stop;
  private final Handler uiHandler=new Handler(Looper.getMainLooper());
  private final Runnable refreshTask=this::refresh;
  private final SharedPreferences.OnSharedPreferenceChangeListener prefListener=(p,k)->uiHandler.post(refreshTask);
  private boolean dark;
  private int bg, surface, ink, muted, accent, onAccent, rim, soft;
  private int dp(float n){return Math.round(getResources().getDisplayMetrics().density*n);}
  private int color(String value){return Color.parseColor(value);}
  private void palette(){
    dark=(getResources().getConfiguration().uiMode&Configuration.UI_MODE_NIGHT_MASK)==Configuration.UI_MODE_NIGHT_YES;
    bg=color(dark?"#0B1920":"#EAF5F4"); surface=color(dark?"#142932":"#F9FFFE");
    ink=color(dark?"#E6F5F4":"#102D36");muted=color(dark?"#ACCFCC":"#41626A");
    accent=color(dark?"#70E1C9":"#006B59");onAccent=color(dark?"#082E28":"#FFFFFF");
    rim=color(dark?"#33545A":"#CAE1DE");soft=color(dark?"#23423F":"#D6EEE9");
  }
  private android.graphics.drawable.GradientDrawable shape(int fill,int r,int stroke){
    android.graphics.drawable.GradientDrawable d=new android.graphics.drawable.GradientDrawable();
    d.setColor(fill);d.setCornerRadius(dp(r));if(stroke!=0)d.setStroke(dp(1),stroke);return d;
  }
  private TextView label(String text,int size,int tint,boolean strong){
    TextView v=new TextView(this);v.setText(text);v.setTextSize(size);v.setTextColor(tint);
    v.setFontFeatureSettings("tnum");v.setBreakStrategy(android.text.Layout.BREAK_STRATEGY_HIGH_QUALITY);
    if(strong)v.setTypeface(Typeface.create("sans-serif-medium",Typeface.NORMAL));
    return v;
  }
  private void heading(TextView v){v.setAccessibilityHeading(true);}
  private LinearLayout stack(){LinearLayout v=new LinearLayout(this);v.setOrientation(LinearLayout.VERTICAL);return v;}
  private void place(LinearLayout p,View child,int top){
    LinearLayout.LayoutParams params=new LinearLayout.LayoutParams(-1,-2);params.topMargin=dp(top);p.addView(child,params);
  }
  private LinearLayout card(LinearLayout parent,int top){
    LinearLayout card=stack();card.setBackground(shape(surface,22,rim));
    int p=dp(18);card.setPadding(p,p,p,p);place(parent,card,top);return card;
  }
  private Button cta(String name,boolean filled){
    Button b=new Button(this);b.setText(name);b.setTextSize(15);b.setAllCaps(false);
    b.setMinHeight(dp(52));b.setMinimumHeight(dp(52));b.setPadding(dp(12),dp(10),dp(12),dp(10));
    b.setTextColor(filled?onAccent:accent);b.setStateListAnimator(null);b.setElevation(0);
    b.setBackground(new android.graphics.drawable.RippleDrawable(
      android.content.res.ColorStateList.valueOf(filled?0x30FFFFFF:0x2034947C),
      shape(filled?accent:surface,15,filled?0:rim),null));
    return b;
  }
  private void addGauge(LinearLayout row,int i,String title,int margin){
    LinearLayout col=stack();col.setPadding(dp(12),dp(11),dp(12),dp(11));col.setBackground(shape(soft,14,0));
    counts[i]=label("0",22,ink,true);counts[i].setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_NONE);
    place(col,counts[i],0);place(col,label(title,13,muted,false),2);
    LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-1,1f);p.setMarginStart(dp(margin));row.addView(col,p);
  }
  private void setCount(int i,long value,String name){
    String formatted=java.text.NumberFormat.getIntegerInstance().format(value);
    counts[i].setText(formatted);counts[i].setContentDescription(name+" "+formatted+"개");
  }
  private SyncPolicy.Settings selection(){
    SyncPolicy.Charging[] choices={SyncPolicy.Charging.REQUIRED,SyncPolicy.Charging.PREFERRED,SyncPolicy.Charging.ANY};
    int selected=chargeSelect.getSelectedItemPosition();
    return new SyncPolicy.Settings(pickedHour,pickedMinute,choices[selected<0||selected>2?1:selected],wifiToggle.isChecked(),batteryToggle.isChecked());
  }
  private void preview(){
    if(example==null)return;
    timeButton.setText(String.format(Locale.getDefault(),"동기화 시각   %02d:%02d",pickedHour,pickedMinute));
    example.setText(SyncPolicy.example(selection()));
  }
  private void requestPhotoPermissions(){
    if(permission(this)){
      refresh();return;
    }
    if(checkSelfPermission(photoPermission())!=PackageManager.PERMISSION_GRANTED){
      if(Build.VERSION.SDK_INT>=34)requestPermissions(new String[]{photoPermission(),Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED},1);
      else requestPermissions(new String[]{photoPermission()},1);
    }else requestPermissions(new String[]{Manifest.permission.ACCESS_MEDIA_LOCATION},2);
  }
  void refresh(){
    if(state==null||isFinishing()||isDestroyed())return;
    SharedPreferences p=prefs(this);
    boolean enabled=p.getBoolean("enabled",false), valid=permission(this), paired=!p.getString("url","").isEmpty();
    state.setText(!enabled?"동기화 꺼짐":valid?"하루 한 번 예약":"사진 권한 필요");
    state.setTextColor(enabled&&valid?accent:ink);
    String status=p.getString("status","");
    detail.setText(!enabled?"사진 권한을 받고 조건을 저장하면 시작합니다.":
      !valid?"사진 전체 접근과 촬영 위치 읽기 권한을 확인하세요.":"앱을 닫아도 실행됩니다. 절전 상태에서는 예정 시각보다 늦어질 수 있습니다.");
    long when=p.getLong("lastRun",0);
    lastRun.setText(when<=0?"실행 기록이 아직 없습니다.":android.text.format.DateFormat.getMediumDateFormat(this).format(new Date(when))+
      " "+android.text.format.DateFormat.getTimeFormat(this).format(new Date(when))+"\n"+status);
    pairState.setText(paired?"연결 코드가 저장돼 있습니다. 그대로 쓰려면 입력란을 비워두세요.":"연결 코드를 비워두면 사진 정보를 이 폰에만 저장합니다.");
    permissionDetail.setText(valid?"사진과 촬영 위치 접근이 허용됐습니다.":"새 사진만 자동으로 확인하려면 사진 전체 접근과 촬영 위치 읽기가 필요합니다.");
    permissionButton.setText(valid?"필요 권한 확인됨":"필요 권한 받기");
    permissionButton.setEnabled(!valid);permissionButton.setAlpha(valid?.65f:1f);
    syncNow.setEnabled(enabled&&valid);syncNow.setAlpha(enabled&&valid?1f:.48f);
    stop.setVisibility(enabled?View.VISIBLE:View.GONE);
    primary.setText(enabled?"설정 저장":"저장하고 시작");
    try(Store s=new Store(this)){
      SQLiteDatabase d=s.getReadableDatabase();
      setCount(0,meta(d,"found",0),"GPS 사진");
      setCount(1,meta(d,"skipped",0),"위치 없음");
      setCount(2,DatabaseUtils.queryNumEntries(d,"queue"),"전송 대기");
      setCount(3,meta(d,"sent",0),"HA 저장");
    }
  }
  @Override public void onCreate(Bundle b){
    super.onCreate(b);palette();
    Window window=getWindow();
    window.setDecorFitsSystemWindows(false);
    window.setStatusBarColor(Color.TRANSPARENT);window.setNavigationBarColor(Color.TRANSPARENT);
    window.setNavigationBarContrastEnforced(false);
    ScrollView root=new ScrollView(this);root.setFillViewport(true);root.setBackgroundColor(bg);root.setClipToPadding(false);
    root.setOnApplyWindowInsetsListener((v,w)->{
      Insets bars=w.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout());
      Insets keyboard=w.getInsets(WindowInsets.Type.ime());
      v.setPadding(bars.left,bars.top,bars.right,Math.max(bars.bottom,keyboard.bottom));return w;
    });
    FrameLayout frame=new FrameLayout(this);root.addView(frame,new ScrollView.LayoutParams(-1,-2));
    LinearLayout box=stack();frame.addView(box,new FrameLayout.LayoutParams(-1,-2,Gravity.TOP|Gravity.CENTER_HORIZONTAL));
    root.addOnLayoutChangeListener((v,left,top,right,bottom,ol,ot,or,ob)->{
      int width=Math.min(dp(600),right-left-root.getPaddingLeft()-root.getPaddingRight());
      if(width>0&&box.getLayoutParams().width!=width){box.getLayoutParams().width=width;box.requestLayout();}
    });
    box.setPadding(dp(20),dp(24),dp(20),dp(26));setContentView(root);
    root.post(()->{
      // The window's DecorView is ready only after content is attached.
      WindowInsetsController controller=root.getWindowInsetsController();
      if(controller!=null){
        int mask=WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS|WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        controller.setSystemBarsAppearance(dark?0:mask,mask);
      }
      root.requestApplyInsets();
    });
    box.setFocusableInTouchMode(true);box.requestFocus();

    LinearLayout top=new LinearLayout(this);top.setGravity(Gravity.CENTER_VERTICAL);place(box,top,0);
    ImageView icon=new ImageView(this);icon.setImageResource(R.drawable.geopense_mark);icon.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
    icon.setBackground(shape(accent,18,0));icon.setPadding(dp(3),dp(3),dp(3),dp(3));top.addView(icon,new LinearLayout.LayoutParams(dp(54),dp(54)));
    LinearLayout title=stack();LinearLayout.LayoutParams titleParams=new LinearLayout.LayoutParams(0,-2,1f);titleParams.setMarginStart(dp(13));top.addView(title,titleParams);
    TextView name=label("Phone Geopense",26,ink,true);heading(name);place(title,name,0);
    place(title,label("사진의 촬영 위치를 집으로",14,muted,false),1);

    LinearLayout panel=card(box,23);
    TextView summary=label("동기화 상태",18,ink,true);heading(summary);place(panel,summary,0);
    state=label("",18,accent,true);state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);place(panel,state,10);
    detail=label("",14,muted,false);place(panel,detail,3);
    counts=new TextView[4];
    LinearLayout row1=new LinearLayout(this);row1.setBaselineAligned(false);addGauge(row1,0,"GPS 사진",0);addGauge(row1,1,"위치 없음",8);place(panel,row1,14);
    LinearLayout row2=new LinearLayout(this);row2.setBaselineAligned(false);addGauge(row2,2,"전송 대기",0);addGauge(row2,3,"HA 저장",8);place(panel,row2,8);

    LinearLayout history=card(box,13);
    TextView historyTitle=label("마지막 실행 결과",18,ink,true);heading(historyTitle);place(history,historyTitle,0);
    lastRun=label("",14,muted,false);lastRun.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);place(history,lastRun,5);

    LinearLayout permissionCard=card(box,13);
    TextView access=label("사진 권한",18,ink,true);heading(access);place(permissionCard,access,0);
    permissionDetail=label("",14,muted,false);place(permissionCard,permissionDetail,5);
    permissionButton=cta("필요 권한 받기",false);place(permissionCard,permissionButton,9);
    permissionButton.setOnClickListener(v->requestPhotoPermissions());

    LinearLayout prefsCard=card(box,13);
    TextView opts=label("동기화 조건",18,ink,true);heading(opts);place(prefsCard,opts,0);
    SyncPolicy.Settings saved=settings(this);pickedHour=saved.hour;pickedMinute=saved.minute;
    timeButton=cta("동기화 시각",false);place(prefsCard,timeButton,10);
    timeButton.setOnClickListener(v->new TimePickerDialog(this,(picker,hour,minute)->{
      pickedHour=hour;pickedMinute=minute;preview();
    },pickedHour,pickedMinute,android.text.format.DateFormat.is24HourFormat(this)).show());
    TextView chargeHeading=label("충전 조건",14,ink,true);place(prefsCard,chargeHeading,12);
    chargeSelect=new Spinner(this,Spinner.MODE_DROPDOWN);chargeSelect.setId(View.generateViewId());chargeHeading.setLabelFor(chargeSelect.getId());
    ArrayAdapter<String> options=new ArrayAdapter<>(this,android.R.layout.simple_spinner_item,new String[]{"충전 필수","충전 우선","충전 무관"});
    options.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);chargeSelect.setAdapter(options);
    chargeSelect.setMinimumHeight(dp(48));chargeSelect.setSelection(saved.charging==SyncPolicy.Charging.REQUIRED?0:saved.charging==SyncPolicy.Charging.PREFERRED?1:2);
    place(prefsCard,chargeSelect,2);

    wifiToggle=new Switch(this);wifiToggle.setText("Wi‑Fi에서만 전송");wifiToggle.setTextColor(ink);wifiToggle.setTextSize(15);wifiToggle.setMinHeight(dp(48));wifiToggle.setChecked(saved.wifiOnly);place(prefsCard,wifiToggle,3);
    place(prefsCard,label("끄면 모바일 데이터로도 전송할 수 있습니다.",13,muted,false),0);
    batteryToggle=new Switch(this);batteryToggle.setText("배터리가 낮으면 미루기");batteryToggle.setTextColor(ink);batteryToggle.setTextSize(15);batteryToggle.setMinHeight(dp(48));batteryToggle.setChecked(saved.batteryNotLow);place(prefsCard,batteryToggle,4);
    TextView sampleTitle=label("현재 조건으로 실행 예시",15,ink,true);heading(sampleTitle);place(prefsCard,sampleTitle,12);
    example=label("",14,muted,false);example.setBackground(shape(soft,13,0));example.setPadding(dp(12),dp(10),dp(12),dp(10));place(prefsCard,example,5);
    place(prefsCard,label("예시는 HA 연결 시 기준입니다. 아래에서 저장하면 실제 예약에 적용됩니다.",13,muted,false),5);
    wifiToggle.setOnCheckedChangeListener((v,on)->preview());batteryToggle.setOnCheckedChangeListener((v,on)->preview());
    chargeSelect.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener(){
      public void onItemSelected(AdapterView<?> parent,View selected,int p,long id){preview();}
      public void onNothingSelected(AdapterView<?> parent){preview();}
    });
    preview();

    LinearLayout config=card(box,13);
    TextView configHeading=label("Home Assistant 연결",18,ink,true);heading(configHeading);place(config,configHeading,0);
    pairState=label("",14,muted,false);place(config,pairState,5);
    TextView fieldLabel=label("HA 연결 코드 (선택)",13,ink,true);place(config,fieldLabel,13);
    input=new EditText(this);input.setId(View.generateViewId());fieldLabel.setLabelFor(input.getId());
    input.setHint("연결 코드 붙여넣기");input.setSingleLine(true);input.setTextSize(15);input.setMinHeight(dp(53));
    input.setTextColor(ink);input.setHintTextColor(muted);input.setSaveEnabled(false);
    input.setInputType(android.text.InputType.TYPE_CLASS_TEXT|android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD|android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
    input.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
    input.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE|android.view.inputmethod.EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
    input.setBackground(shape(bg,14,rim));input.setPadding(dp(12),dp(10),dp(12),dp(10));place(config,input,6);
    input.setOnEditorActionListener((v,id,event)->{
      if(id!=android.view.inputmethod.EditorInfo.IME_ACTION_DONE)return false;
      startPressed();return true;
    });
    primary=cta("저장하고 시작",true);place(config,primary,12);primary.setOnClickListener(v->startPressed());
    syncNow=cta("지금 확인 (저장된 조건 적용)",false);place(config,syncNow,8);
    syncNow.setOnClickListener(v->{
      if(manualJob(this)){
        uiHandler.removeCallbacks(refreshTask);uiHandler.postDelayed(refreshTask,8000);
        Toast.makeText(this,"확인을 요청했습니다.",Toast.LENGTH_SHORT).show();
      }
      refresh();
    });
    stop=cta("수집·전송 끄기",false);place(config,stop,8);
    stop.setOnClickListener(v->{prefs(this).edit().putBoolean("enabled",false).apply();getSystemService(JobScheduler.class).cancelAll();refresh();});

    LinearLayout note=card(box,13);
    privacy=label("사진 원본은 이 폰에 남습니다",15,ink,true);heading(privacy);place(note,privacy,0);
    place(note,label("수집을 켠 뒤 기본 카메라 폴더에 추가된 사진의 촬영 시각과 사진 속 GPS만 사용합니다. 현재 위치를 추적하지 않고, HTTPS로만 전송합니다. 알림창에 상시 알림을 표시하지 않습니다.",14,muted,false),5);
    refresh();dailyJobs(this,false);
  }
  @Override protected void onStart(){super.onStart();prefs(this).registerOnSharedPreferenceChangeListener(prefListener);refresh();}
  @Override protected void onStop(){prefs(this).unregisterOnSharedPreferenceChangeListener(prefListener);uiHandler.removeCallbacks(refreshTask);super.onStop();}
  void startPressed(){
    String value=input.getText().toString().trim();SharedPreferences p=prefs(this);
    if(!value.isEmpty()){
      String[] x=value.split("\\|",-1);
      try{if(x.length!=2||!x[1].matches("[a-f0-9]{64}"))throw new IllegalArgumentException();endpoint(x[0]);}
      catch(Exception e){Toast.makeText(this,"연결 코드를 확인하세요",Toast.LENGTH_LONG).show();return;}
      p.edit().putString("url",x[0]).putString("key",x[1]).apply();input.setText("");
    }
    SyncPolicy.Settings opts=selection();
    p.edit().putInt("hour",opts.hour).putInt("minute",opts.minute).putString("charge",opts.charging.name())
      .putBoolean("wifi",opts.wifiOnly).putBoolean("battery",opts.batteryNotLow).apply();
    if(!permission(this)){
      Toast.makeText(this,"먼저 ‘필요 권한 받기’를 눌러 주세요.",Toast.LENGTH_LONG).show();refresh();return;
    }
    activate();
  }
  void activate(){
    SharedPreferences p=prefs(this);SharedPreferences.Editor e=p.edit().putBoolean("enabled",true);
    if(!p.contains("since"))e.putLong("since",System.currentTimeMillis()/1000).putString("source",UUID.randomUUID().toString());
    e.apply();boolean queued=dailyJobs(this,true);refresh();
    Toast.makeText(this,queued?"조건을 저장했습니다.":"예약하지 못했습니다. 설정을 다시 확인하세요.",Toast.LENGTH_SHORT).show();
  }
  @Override public void onRequestPermissionsResult(int req,String[] perms,int[] result){
    super.onRequestPermissionsResult(req,perms,result);
    if(req==1&&checkSelfPermission(photoPermission())==PackageManager.PERMISSION_GRANTED&&!permission(this))
      requestPermissions(new String[]{Manifest.permission.ACCESS_MEDIA_LOCATION},2);
    else refresh();
  }
}
