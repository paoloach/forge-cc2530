//! Local date and time with no extra crates.

pub struct Now {
    pub year: u32,
    pub month: u32,
    pub day: u32,
    pub hour: u32,
    pub min: u32,
    pub sec: u32,
}

#[cfg(windows)]
pub fn now() -> Now {
    #[repr(C)]
    struct St {
        y: u16,
        mo: u16,
        dow: u16,
        d: u16,
        h: u16,
        mi: u16,
        s: u16,
        ms: u16,
    }
    extern "system" {
        fn GetLocalTime(st: *mut St);
    }
    let mut t = St { y: 0, mo: 0, dow: 0, d: 0, h: 0, mi: 0, s: 0, ms: 0 };
    unsafe { GetLocalTime(&mut t) };
    Now { year: t.y as u32, month: t.mo as u32, day: t.d as u32, hour: t.h as u32, min: t.mi as u32, sec: t.s as u32 }
}

#[cfg(not(windows))]
pub fn now() -> Now {
    #[repr(C)]
    struct Tm {
        sec: i32,
        min: i32,
        hour: i32,
        mday: i32,
        mon: i32,
        year: i32,
        wday: i32,
        yday: i32,
        isdst: i32,
        gmtoff: i64,
        zone: *const u8,
    }
    extern "C" {
        fn time(t: *mut i64) -> i64;
        fn localtime_r(t: *const i64, tm: *mut Tm) -> *mut Tm;
    }
    let mut tm = Tm { sec: 0, min: 0, hour: 0, mday: 0, mon: 0, year: 0, wday: 0, yday: 0, isdst: 0, gmtoff: 0, zone: std::ptr::null() };
    unsafe {
        let t = time(std::ptr::null_mut());
        localtime_r(&t, &mut tm);
    }
    Now { year: (tm.year + 1900) as u32, month: (tm.mon + 1) as u32, day: tm.mday as u32, hour: tm.hour as u32, min: tm.min as u32, sec: tm.sec as u32 }
}

const MONTHS: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

impl Now {
    /// `30/Nov/2026  18:36:46`
    pub fn header(&self) -> String {
        format!("{:02}/{}/{}  {:02}:{:02}:{:02}", self.day, MONTHS[(self.month as usize + 11) % 12], self.year, self.hour, self.min, self.sec)
    }
}
