import java.util.*;
import java.nio.charset.StandardCharsets;

/** Host-only, isolated accessibility fixture for RoomCapture's actual setText dispatch. */
public class EditorProbe {
    static class Field {
        int source, window=42, writes, limit=100;
        String text="";
        Field(int source){this.source=source;}
        public boolean equals(Object other){
            if(!(other instanceof Field))return false;
            Field f=(Field)other;
            return source==f.source&&window==f.window;
        }
        public int hashCode(){return Objects.hash(window,source);}
        public int getWindowId(){return window;}
        public String getPackageName(){return "lab.form";}
        public String getClassName(){return "android.widget.EditText";}
        public String getViewIdResourceName(){return "id/body";}
        public int getInputType(){return 131073;}
        public boolean isMultiLine(){return true;}
        public int getMaxTextLength(){return limit;}
        public boolean isPassword(){return false;}
        public boolean isEditable(){return true;}
        public boolean isEnabled(){return true;}
        public boolean isFocused(){return true;}
        public boolean isVisibleToUser(){return true;}
        public String getHintText(){return "Note";}
        public boolean isShowingHintText(){return text.isEmpty();}
        public String getContentDescription(){return "";}
        public String getText(){return text;}
        public int getChildCount(){return 0;}
        public void getBoundsInScreen(EditorProbe rect){}
        public boolean performAction(int action, android.os.Bundle bundle){
            if(action!=2097152)throw new AssertionError("Only ACTION_SET_TEXT is permitted");
            writes++;
            text=bundle.value.toString();
            return true;
        }
    }
    public Object topActivity=this;
    public List<?> getTasks(int n,boolean a,boolean b,int display){return Collections.singletonList(this);}
    public String getPackageName(){return "lab.form";}
    public String flattenToShortString(){return "lab.form/.Main";}
    public List<?> getWindows(){return Collections.emptyList();}
    public boolean isKeyguardLocked(){return false;}
    Field current,next;
    public Field getRootInActiveWindow(){
        Field result=current;
        if(next!=null){current=next;next=null;}
        return result;
    }
    public boolean contains(int x,int y){return true;}
    static void require(boolean value){if(!value)throw new AssertionError();}
    static String encoded(String value){
        return Base64.getEncoder().encodeToString(value.getBytes(StandardCharsets.UTF_8));
    }
    boolean run(String token,String text) throws Exception {
        String[] cmd={"edit","a".repeat(32),"0",encoded(flattenToShortString()),"200","300",
                encoded(""),encoded(text),token,"f".repeat(64)};
        return RoomCapture.setText(cmd,this,this,this,this);
    }
    public static void main(String[] args) throws Exception {
        EditorProbe env=new EditorProbe();
        env.current=new Field(1);
        StringBuilder metadata=new StringBuilder();
        RoomCapture.describeEditor(env.current,metadata);
        String token=RoomCapture.editorToken;
        require(metadata.toString().contains(token));
        String payload="Bonjour 🌍\n東京!";
        Field other=new Field(2);
        env.next=other; // replace focus between the two native focus reads
        require(!env.run(token,payload)&&other.writes==0);
        env.current=new Field(1);
        env.current.window=43;
        require(!env.run(token,payload));
        env.current=new Field(1);
        env.current.limit=8;
        require(!env.run(token,payload));
        env.current=new Field(1);
        env.current.text="Independent edit";
        require(!env.run(token,payload));
        env.current.text="";
        require(env.run(token,payload)&&payload.equals(env.current.text));
        env.current.text="";
        require(!env.run(token,payload)&&env.current.writes==1);
        RoomCapture.clearEditor();
        RoomCapture.describeEditor(env.current,new StringBuilder());
        require(!env.run(token,payload)&&env.current.writes==1);
    }
}
