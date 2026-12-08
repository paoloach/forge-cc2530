//! An introsort with the same element moves as the Microsoft C++ library's `std::sort`
//! (median-of-three / ninther pivot, fat partition, insertion sort below 32 elements, heap sort
//! after too many divisions). Elements that compare equal therefore end up in the same order as
//! in the original linker, which matters for where equal-size blocks are placed.
//!
//! `less(a, b)` is true when `a` must come before `b`.

const ISORT_MAX: usize = 32;

pub fn sort_by<T, F: Fn(&T, &T) -> bool>(v: &mut [T], less: F) {
    let n = v.len();
    sort1(v, 0, n, n, &less);
}

fn med3<T, F: Fn(&T, &T) -> bool>(v: &mut [T], first: usize, mid: usize, last: usize, less: &F) {
    if less(&v[mid], &v[first]) {
        v.swap(mid, first);
    }
    if less(&v[last], &v[mid]) {
        v.swap(last, mid);
        if less(&v[mid], &v[first]) {
            v.swap(mid, first);
        }
    }
}

fn guess_median<T, F: Fn(&T, &T) -> bool>(v: &mut [T], first: usize, mid: usize, last: usize, less: &F) {
    let count = last - first;
    if 40 < count {
        let step = (count + 1) >> 3;
        let two = step << 1;
        med3(v, first, first + step, first + two, less);
        med3(v, mid - step, mid, mid + step, less);
        med3(v, last - two, last - step, last, less);
        med3(v, first + step, mid, last - step, less);
    } else {
        med3(v, first, mid, last, less);
    }
}

fn partition<T, F: Fn(&T, &T) -> bool>(v: &mut [T], first: usize, last: usize, less: &F) -> (usize, usize) {
    let mid = first + ((last - first) >> 1);
    guess_median(v, first, mid, last - 1, less);
    let mut pfirst = mid;
    let mut plast = pfirst + 1;
    while first < pfirst && !less(&v[pfirst - 1], &v[pfirst]) && !less(&v[pfirst], &v[pfirst - 1]) {
        pfirst -= 1;
    }
    while plast < last && !less(&v[plast], &v[pfirst]) && !less(&v[pfirst], &v[plast]) {
        plast += 1;
    }
    let mut gfirst = plast;
    let mut glast = pfirst;
    loop {
        while gfirst < last {
            if less(&v[pfirst], &v[gfirst]) {
            } else if less(&v[gfirst], &v[pfirst]) {
                break;
            } else if plast != gfirst {
                v.swap(plast, gfirst);
                plast += 1;
            } else {
                plast += 1;
            }
            gfirst += 1;
        }
        while first < glast {
            if less(&v[glast - 1], &v[pfirst]) {
            } else if less(&v[pfirst], &v[glast - 1]) {
                break;
            } else {
                pfirst -= 1;
                if pfirst != glast - 1 {
                    v.swap(pfirst, glast - 1);
                }
            }
            glast -= 1;
        }
        if glast == first && gfirst == last {
            return (pfirst, plast);
        }
        if glast == first {
            // no room at bottom, rotate pivot upward
            if plast != gfirst {
                v.swap(pfirst, plast);
            }
            plast += 1;
            v.swap(pfirst, gfirst);
            pfirst += 1;
            gfirst += 1;
        } else if gfirst == last {
            // no room at top, rotate pivot downward
            glast -= 1;
            pfirst -= 1;
            if glast != pfirst {
                v.swap(glast, pfirst);
            }
            plast -= 1;
            v.swap(pfirst, plast);
        } else {
            glast -= 1;
            v.swap(gfirst, glast);
            gfirst += 1;
        }
    }
}

fn insertion<T, F: Fn(&T, &T) -> bool>(v: &mut [T], first: usize, last: usize, less: &F) {
    if first == last {
        return;
    }
    let mut next = first + 1;
    while next != last {
        if less(&v[next], &v[first]) {
            // new earliest element: move to front
            v[first..=next].rotate_right(1);
        } else {
            let mut hole = next;
            while less(&v[hole], &v[hole - 1]) {
                v.swap(hole, hole - 1);
                hole -= 1;
            }
        }
        next += 1;
    }
}

fn push_heap_by_index<T, F: Fn(&T, &T) -> bool>(v: &mut [T], base: usize, mut hole: usize, top: usize, less: &F) {
    // value currently at base+hole sifts up
    while top < hole {
        let idx = (hole - 1) >> 1;
        if less(&v[base + idx], &v[base + hole]) {
            v.swap(base + idx, base + hole);
            hole = idx;
        } else {
            break;
        }
    }
}

fn adjust_heap<T, F: Fn(&T, &T) -> bool>(v: &mut [T], base: usize, mut hole: usize, bottom: usize, less: &F) {
    let top = hole;
    let mut idx = hole;
    let max_seq = if bottom > 0 { (bottom - 1) >> 1 } else { 0 };
    while idx < max_seq {
        idx = 2 * idx + 2;
        if less(&v[base + idx], &v[base + idx - 1]) {
            idx -= 1;
        }
        v.swap(base + hole, base + idx);
        hole = idx;
    }
    if idx == max_seq && bottom % 2 == 0 {
        v.swap(base + hole, base + bottom - 1);
        hole = bottom - 1;
    }
    push_heap_by_index(v, base, hole, top, less);
}

fn heap_sort<T, F: Fn(&T, &T) -> bool>(v: &mut [T], first: usize, last: usize, less: &F) {
    let n = last - first;
    // make heap
    let mut hole = n >> 1;
    while hole > 0 {
        hole -= 1;
        adjust_heap(v, first, hole, n, less);
    }
    // sort heap
    let mut end = n;
    while end >= 2 {
        end -= 1;
        v.swap(first, first + end);
        adjust_heap(v, first, 0, end, less);
    }
}

fn sort1<T, F: Fn(&T, &T) -> bool>(v: &mut [T], mut first: usize, mut last: usize, mut ideal: usize, less: &F) {
    let mut count = last - first;
    while ISORT_MAX < count && 0 < ideal {
        let (m1, m2) = partition(v, first, last, less);
        ideal = (ideal >> 1) + (ideal >> 2);
        if m1 - first < last - m2 {
            sort1(v, first, m1, ideal, less);
            first = m2;
        } else {
            sort1(v, m2, last, ideal, less);
            last = m1;
        }
        count = last - first;
    }
    if ISORT_MAX < count {
        heap_sort(v, first, last, less);
    } else if 2 <= count {
        insertion(v, first, last, less);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sorts() {
        let mut v: Vec<u32> = (0..500).map(|i| (i * 7919) % 101).collect();
        sort_by(&mut v, |a, b| a > b);
        for w in v.windows(2) {
            assert!(w[0] >= w[1]);
        }
    }
}
