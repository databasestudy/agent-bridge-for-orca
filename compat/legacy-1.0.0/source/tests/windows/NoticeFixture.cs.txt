using System;
using System.IO;
class NoticeFixture {
    public static void Main(){
        File.WriteAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"test-notice-"+Guid.NewGuid().ToString("N")),"");
    }
}
