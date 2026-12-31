#include "render.h"
#include "../il2cpp-tabledefs.h"
namespace dumper::report {
void field_text(format::Text& out, const Declaration& r) {
    out << '\t' << format::access(r.flags, false);
    if (r.flags & FIELD_ATTRIBUTE_LITERAL)
        out << "const ";
    else {
        if (r.flags & FIELD_ATTRIBUTE_STATIC)
            out << "static ";
        if (r.flags & FIELD_ATTRIBUTE_INIT_ONLY)
            out << "readonly ";
    }
    out << r.type << ' ' << r.name;
    if (r.flags & FIELD_ATTRIBUTE_LITERAL) {
        if (r.value.state == "available" || r.value.state == "null")
            out << " = " << r.value.literal;
        else
            out << " /* value " << r.value.state << " */";
    }
    out << "; // ";
    if (!r.offset)
        out << "-1 (thread static)";
    else {
        out << "0x";
        out.hex(*r.offset);
    }
    out << '\n';
}
void method_begin(format::Text& out, const Declaration& r) {
    out << "\t// RVA: ";
    if (r.rva) {
        out << "0x";
        out.hex(*r.rva);
    } else
        out << "unavailable";
    out << " VA: 0x";
    out.hex(r.va.value_or(0));
    out << "\n\t";
    format::modifiers(out, r.flags);
    if (r.implementation) {
        out << "/* impl=0x";
        out.hex(r.implementation);
        out << " */ ";
    }
    if (r.byref.value_or(false))
        out << "ref ";
    out << r.type << ' ' << r.name << '(';
}
void method_end(format::Text& out, const Declaration& r) {
    const bool external =
        (r.flags & (METHOD_ATTRIBUTE_ABSTRACT | METHOD_ATTRIBUTE_PINVOKE_IMPL)) ||
        (r.implementation & METHOD_IMPL_ATTRIBUTE_INTERNAL_CALL) ||
        (r.implementation & METHOD_IMPL_ATTRIBUTE_CODE_TYPE_MASK) == METHOD_IMPL_ATTRIBUTE_NATIVE ||
        (r.implementation & METHOD_IMPL_ATTRIBUTE_CODE_TYPE_MASK) == METHOD_IMPL_ATTRIBUTE_RUNTIME;
    out << (external ? ");\n" : ") { }\n");
}
void parameter_text(format::Text& out, const Parameter& p) {
    if (p.byref.value_or(false)) {
        const auto direction = p.flags & (PARAM_ATTRIBUTE_IN | PARAM_ATTRIBUTE_OUT);
        out << (direction == PARAM_ATTRIBUTE_OUT  ? "out "
                : direction == PARAM_ATTRIBUTE_IN ? "in "
                                                  : "ref ");
    } else {
        if (p.flags & PARAM_ATTRIBUTE_IN)
            out << "[In] ";
        if (p.flags & PARAM_ATTRIBUTE_OUT)
            out << "[Out] ";
    }
    out << p.type << ' ' << p.name;
    if (p.flags & PARAM_ATTRIBUTE_HAS_DEFAULT)
        out << " /* default unavailable */";
    else if (p.flags & PARAM_ATTRIBUTE_OPTIONAL)
        out << " /* optional */";
}
void property_begin(format::Text& out, const Declaration& r) {
    out << '\t';
    format::modifiers(out, r.flags);
    if (r.byref.value_or(false))
        out << "ref ";
    out << r.type << ' ' << r.name;
    if (r.count && *r.count)
        out << '[';
}
void property_end(format::Text& out, const Declaration& r) {
    if (r.count && *r.count)
        out << ']';
    const auto access = format::property_access(r.getter.has_value(), r.getter.value_or(0),
                                                r.setter.has_value(), r.setter.value_or(0));
    out << " { ";
    if (r.getter)
        out << access.getter << "get; ";
    if (r.setter)
        out << access.setter << "set; ";
    out << "}\n";
}
} // namespace dumper::report
